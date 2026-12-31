"""Unit tests for scripts/sync_food_data.py."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import sync_food_data as sfd  # noqa: E402


def _make_temp_repo(tmp: str) -> Path:
    root = Path(tmp)
    shutil.copytree(REPO_ROOT / "data", root / "data")
    shutil.copy2(REPO_ROOT / "LICENSE-ODbL-1.0.txt", root / "LICENSE-ODbL-1.0.txt")
    shutil.copy2(REPO_ROOT / "LICENSE-MIT.txt", root / "LICENSE-MIT.txt")
    shutil.copy2(REPO_ROOT / "README.md", root / "README.md")
    return root


class SyncFoodDataTests(unittest.TestCase):
    def test_real_repository_passes_audit(self) -> None:
        self.assertEqual(sfd.audit_repo(REPO_ROOT), [])

    def test_rejects_atwater_drift_over_15_percent(self) -> None:
        item = {
            "id": "bad_atwater",
            "name": "Bad Energy",
            "source": "USDA FoodData Central",
            "fdcId": "FDC-1",
            "license": "CC0-1.0",
            "attributionNote": "test",
            "kcalPer100g": 400,
            "proteinPer100g": 10,
            "carbsPer100g": 10,
            "fiberPer100g": 0,
            "fatPer100g": 10,
            "sodiumMgPer100g": 100,
        }
        errs = sfd.audit_item(item, "CC0-1.0")
        self.assertTrue(any("Atwater" in e for e in errs), errs)

    def test_rejects_negative_nan_inf_bool_and_fiber_gt_carbs(self) -> None:
        base = {
            "id": "x",
            "name": "X",
            "source": "USDA FoodData Central",
            "fdcId": "FDC-1",
            "license": "CC0-1.0",
            "attributionNote": "test",
            "kcalPer100g": 100,
            "proteinPer100g": 5,
            "carbsPer100g": 10,
            "fiberPer100g": 1,
            "fatPer100g": 4,
            "sodiumMgPer100g": 10,
        }
        for bad_val in (-5, float("nan"), float("inf"), True):
            bad = dict(base, kcalPer100g=bad_val)
            self.assertTrue(
                any("finite number" in e for e in sfd.audit_item(bad, "CC0-1.0")),
                f"Expected rejection for {bad_val!r}",
            )
        bad_fiber = dict(base, carbsPer100g=2, fiberPer100g=5)
        self.assertTrue(any("fiberPer100g" in e for e in sfd.audit_item(bad_fiber, "CC0-1.0")))

    def test_audit_hardening_fdc_id_bool_schema_empty_usda_array_root_license(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_temp_repo(tmp)
            # Malformed fdcId
            toppings_path = root / "data" / "usda_cc0_toppings.json"
            toppings = json.loads(toppings_path.read_text(encoding="utf-8"))
            toppings["items"][0]["fdcId"] = "FDC-bad/../123"
            toppings["schemaVersion"] = True
            toppings_path.write_text(json.dumps(toppings), encoding="utf-8")
            errs = sfd.audit_repo(root)
            self.assertTrue(any("FDC-<digits>" in e for e in errs), errs)
            self.assertTrue(any("schemaVersion" in e for e in errs), errs)

            # Empty USDA dataset rejected
            toppings["schemaVersion"] = 1
            toppings["items"] = []
            toppings_path.write_text(json.dumps(toppings), encoding="utf-8")
            errs2 = sfd.audit_repo(root)
            self.assertTrue(any("must not be empty" in e for e in errs2), errs2)

            # JSON array root rejected without AttributeError
            toppings_path.write_text("[]", encoding="utf-8")
            errs3 = sfd.audit_repo(root)
            self.assertTrue(any("JSON root must be an object" in e for e in errs3), errs3)

            # Bogus 1KB license file rejected
            (root / "LICENSE-ODbL-1.0.txt").write_text("A" * 2000, encoding="utf-8")
            (root / "LICENSE-MIT.txt").write_text("Not MIT", encoding="utf-8")
            errs4 = sfd.audit_repo(root)
            self.assertTrue(any("ODbL marker" in e for e in errs4), errs4)
            self.assertTrue(any("LICENSE-MIT.txt" in e for e in errs4), errs4)

    def test_rejects_missing_license_and_odbl_attribution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(REPO_ROOT / "data", root / "data")
            (root / "README.md").write_text("# Incomplete\n", encoding="utf-8")
            errs = sfd.audit_repo(root)
            self.assertTrue(any("LICENSE-ODbL-1.0.txt" in e for e in errs))
            self.assertTrue(any("§4.2–4.3" in e for e in errs))
            self.assertTrue(any("LICENSE-MIT.txt" in e for e in errs))

            off_path = root / "data" / "off_pizza_extract.json"
            off = json.loads(off_path.read_text(encoding="utf-8"))
            off["attribution"] = ""
            off_path.write_text(json.dumps(off), encoding="utf-8")
            errs2 = sfd.audit_repo(root)
            self.assertTrue(any("Open Food Facts contributors" in e for e in errs2))

    def test_odbl_item_requires_barcode_and_matching_license(self) -> None:
        bad = {
            "id": "off_bad",
            "name": "Mozzarella",
            "source": "Open Food Facts",
            "license": "CC0-1.0",
            "attributionNote": "test",
            "kcalPer100g": 300,
            "proteinPer100g": 22,
            "carbsPer100g": 2,
            "fiberPer100g": 0,
            "fatPer100g": 22,
            "sodiumMgPer100g": 600,
        }
        errs = sfd.audit_item(bad, "ODbL-1.0")
        self.assertTrue(any("license" in e for e in errs))
        self.assertTrue(any("code" in e for e in errs))

    def test_sync_usda_uses_header_batches_validates_units_and_writes_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_temp_repo(tmp)
            requests_seen: list[object] = []

            def fake_fetch(req):
                requests_seen.append(req)
                # Ensure secret key is NEVER in URL query string
                self.assertNotIn("api_key", req.full_url)
                self.assertEqual(req.get_header("X-api-key"), "SECRET_TEST_KEY")
                body = json.loads(req.data.decode("utf-8"))
                out = []
                for fid in body["fdcIds"]:
                    if fid == 171413:  # olive oil
                        out.append({
                            "fdcId": fid,
                            "foodNutrients": [
                                # Wrong unit (kJ) must be ignored!
                                {"number": "208", "unitName": "kJ", "amount": 3700},
                                {"number": "208", "unitName": "kcal", "amount": 884},
                                # bool & negative must be ignored!
                                {"number": "204", "unitName": "g", "amount": True},
                                {"number": "307", "unitName": "mg", "amount": -10},
                            ],
                        })
                    elif fid == 168896:  # bread flour slight sodium update
                        out.append({
                            "fdcId": fid,
                            "foodNutrients": [
                                {"number": "307", "unitName": "mg", "amount": 3},
                            ],
                        })
                return out

            with mock.patch.dict("os.environ", {"USDA_FDC_API_KEY": "SECRET_TEST_KEY"}):
                updated = sfd.sync_usda(root, fetch_fn=fake_fetch)
            self.assertEqual(updated, 1)
            # 24 unique FDC IDs across 25 entries (171413 deduplicated) -> 2 batched POSTs
            self.assertEqual(len(requests_seen), 2)
            dough = json.loads((root / "data" / "usda_cc0_dough_ingredients.json").read_text(encoding="utf-8"))
            flour = next(i for i in dough["items"] if i["id"] == "bread_flour")
            oil = next(i for i in dough["items"] if i["id"] == "olive_oil")
            self.assertEqual(flour["sodiumMgPer100g"], 3.0)
            self.assertEqual(oil["fatPer100g"], 100.0)
            self.assertEqual(oil["sodiumMgPer100g"], 2.0)

    def test_sync_off_handles_null_fiber_strings_bool_salt_fallback_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_temp_repo(tmp)
            urls_seen: list[str] = []

            def fake_fetch(req):
                urls_seen.append(req.full_url)
                return {
                    "products": [
                        # Valid product with fiber=null & salt_100g-only
                        {
                            "code": "12345",
                            "product_name": "Fresh Mozz",
                            "nutriments": {
                                "energy-kcal_100g": 240,
                                "proteins_100g": 18,
                                "carbohydrates_100g": 2,
                                "fiber_100g": None,
                                "fat_100g": 18,
                                "salt_100g": 1.0,
                            },
                        },
                        # Duplicate barcode across categories
                        {
                            "code": "12345",
                            "product_name": "Fresh Mozz Dup",
                            "nutriments": {
                                "energy-kcal_100g": 240,
                                "proteins_100g": 18,
                                "carbohydrates_100g": 2,
                                "fat_100g": 18,
                                "salt_100g": 1.0,
                            },
                        },
                        # Invalid strings / bool skipped safely
                        {
                            "code": "99999",
                            "product_name": "Broken Row",
                            "nutriments": {
                                "energy-kcal_100g": "N/A",
                                "proteins_100g": True,
                                "carbohydrates_100g": "",
                                "fat_100g": 10,
                                "sodium_100g": 0.5,
                            },
                        },
                    ]
                }

            count = sfd.sync_off(root, fetch_fn=fake_fetch)
            self.assertEqual(len(urls_seen), 2)
            self.assertEqual(count, 1)
            payload = json.loads((root / "data" / "off_pizza_extract.json").read_text(encoding="utf-8"))
            item = payload["items"][0]
            self.assertEqual(item["code"], "12345")
            self.assertEqual(item["fiberPer100g"], 0.0)
            self.assertEqual(item["sodiumMgPer100g"], 400.0)
            self.assertIn("Open Food Facts contributors", item["attributionNote"])

    def test_sync_off_refuses_to_overwrite_with_zero_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_temp_repo(tmp)
            orig = (root / "data" / "off_pizza_extract.json").read_text(encoding="utf-8")
            with self.assertRaises(RuntimeError):
                sfd.sync_off(root, fetch_fn=lambda req: {"products": []})
            self.assertEqual((root / "data" / "off_pizza_extract.json").read_text(encoding="utf-8"), orig)

    def test_main_audit_flag(self) -> None:
        self.assertEqual(sfd.main(["--root", str(REPO_ROOT), "--audit"]), 0)


if __name__ == "__main__":
    unittest.main()
