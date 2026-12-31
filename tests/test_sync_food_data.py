"""Unit tests for scripts/sync_food_data.py."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import sync_food_data as sfd  # noqa: E402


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
            "kcalPer100g": 400,
            "proteinPer100g": 10,
            "carbsPer100g": 10,
            "fiberPer100g": 0,
            "fatPer100g": 10,
            "sodiumMgPer100g": 100,
        }
        errs = sfd.audit_item(item, "CC0-1.0")
        self.assertTrue(any("Atwater" in e for e in errs), errs)

    def test_rejects_negative_nan_and_fiber_gt_carbs(self) -> None:
        base = {
            "id": "x",
            "name": "X",
            "source": "USDA FoodData Central",
            "fdcId": "FDC-1",
            "license": "CC0-1.0",
            "kcalPer100g": 100,
            "proteinPer100g": 5,
            "carbsPer100g": 10,
            "fiberPer100g": 1,
            "fatPer100g": 4,
            "sodiumMgPer100g": 10,
        }
        bad_neg = dict(base, kcalPer100g=-5)
        self.assertTrue(any("finite number" in e for e in sfd.audit_item(bad_neg, "CC0-1.0")))

        bad_nan = dict(base, fatPer100g=float("nan"))
        self.assertTrue(any("finite number" in e for e in sfd.audit_item(bad_nan, "CC0-1.0")))

        bad_fiber = dict(base, carbsPer100g=2, fiberPer100g=5)
        self.assertTrue(any("fiberPer100g" in e for e in sfd.audit_item(bad_fiber, "CC0-1.0")))

    def test_rejects_missing_license_and_odbl_attribution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(REPO_ROOT / "data", root / "data")
            (root / "README.md").write_text("# Incomplete\n", encoding="utf-8")
            errs = sfd.audit_repo(root)
            self.assertTrue(any("LICENSE-ODbL-1.0.txt" in e for e in errs))
            self.assertTrue(any("ODbL §4.5–4.7" in e for e in errs))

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


if __name__ == "__main__":
    unittest.main()
