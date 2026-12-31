#!/usr/bin/env python3
"""Zero-secret nutrition dataset auditor and monthly sync CLI for DoughScale."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REQUIRED_LICENSE_FILE = "LICENSE-ODbL-1.0.txt"
REQUIRED_README_PHRASES = (
    "ODbL-1.0",
    "ODbL §4.5–4.7",
    "Open Food Facts contributors",
    "USDA FoodData Central",
    "CC0-1.0",
)
NUTRIENT_KEYS = (
    "kcalPer100g",
    "proteinPer100g",
    "carbsPer100g",
    "fiberPer100g",
    "fatPer100g",
    "sodiumMgPer100g",
)
ATWATER_TOLERANCE = 0.15


def _is_valid_non_negative_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and value >= 0.0


def audit_item(item: dict[str, Any], dataset_license: str) -> list[str]:
    """Validate one nutrition entry and return a list of error strings."""
    errors: list[str] = []
    item_id = item.get("id")
    if not isinstance(item_id, str) or not item_id.strip():
        return ["Item missing non-blank 'id'."]

    for key in ("name", "source", "license"):
        val = item.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{item_id}: missing non-blank '{key}'.")

    if item.get("license") != dataset_license:
        errors.append(
            f"{item_id}: license '{item.get('license')}' != dataset '{dataset_license}'."
        )

    if dataset_license == "CC0-1.0":
        fdc_id = item.get("fdcId")
        if not isinstance(fdc_id, str) or not fdc_id.startswith("FDC-"):
            errors.append(f"{item_id}: CC0 item must declare 'fdcId' starting with 'FDC-'.")
    elif dataset_license == "ODbL-1.0":
        code = item.get("code")
        if not isinstance(code, str) or not code.strip():
            errors.append(f"{item_id}: ODbL item must declare non-blank OFF 'code'.")

    for key in NUTRIENT_KEYS:
        if key not in item or not _is_valid_non_negative_number(item[key]):
            errors.append(f"{item_id}: '{key}' must be a finite number >= 0.")

    if errors:
        return errors

    kcal = float(item["kcalPer100g"])
    protein = float(item["proteinPer100g"])
    carbs = float(item["carbsPer100g"])
    fiber = float(item["fiberPer100g"])
    fat = float(item["fatPer100g"])

    if fiber > carbs:
        errors.append(
            f"{item_id}: fiberPer100g ({fiber}) exceeds carbsPer100g ({carbs})."
        )
        return errors

    atwater = 4.0 * protein + 4.0 * (carbs - fiber) + 2.0 * fiber + 9.0 * fat
    denom = max(kcal, 1.0)
    rel_diff = abs(kcal - atwater) / denom
    if rel_diff > ATWATER_TOLERANCE:
        errors.append(
            f"{item_id}: fails fiber-adjusted Atwater ±15% "
            f"(kcal={kcal}, atwater={atwater:.1f}, diff={rel_diff * 100:.1f}%)."
        )
    return errors


def audit_repo(repo_root: Path) -> list[str]:
    """Audit license file, ODbL/CC0 README notices, and all data/*.json files."""
    errors: list[str] = []

    license_path = repo_root / REQUIRED_LICENSE_FILE
    if not license_path.is_file() or license_path.stat().st_size < 1000:
        errors.append(f"Missing or truncated {REQUIRED_LICENSE_FILE}.")

    readme_path = repo_root / "README.md"
    if not readme_path.is_file():
        errors.append("Missing README.md.")
    else:
        readme = readme_path.read_text(encoding="utf-8")
        for phrase in REQUIRED_README_PHRASES:
            if phrase not in readme:
                errors.append(f"README.md missing required notice phrase: '{phrase}'.")

    expected_datasets = {
        "usda_cc0_toppings.json": "CC0-1.0",
        "usda_cc0_dough_ingredients.json": "CC0-1.0",
        "off_pizza_extract.json": "ODbL-1.0",
    }
    data_dir = repo_root / "data"
    for filename, expected_lic in expected_datasets.items():
        path = data_dir / filename
        if not path.is_file():
            errors.append(f"Missing dataset file: data/{filename}.")
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"data/{filename}: invalid JSON ({exc}).")
            continue
        if payload.get("schemaVersion") != 1:
            errors.append(f"data/{filename}: unsupported schemaVersion {payload.get('schemaVersion')}.")
        if payload.get("license") != expected_lic:
            errors.append(f"data/{filename}: expected license '{expected_lic}', got '{payload.get('license')}'.")
        if expected_lic == "ODbL-1.0" and "Open Food Facts contributors" not in str(payload.get("attribution", "")):
            errors.append(f"data/{filename}: missing Open Food Facts contributors attribution.")
        items = payload.get("items")
        if not isinstance(items, list):
            errors.append(f"data/{filename}: 'items' must be a list.")
            continue
        seen_ids: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                errors.append(f"data/{filename}: item must be an object.")
                continue
            item_id = item.get("id")
            if isinstance(item_id, str):
                if item_id in seen_ids:
                    errors.append(f"data/{filename}: duplicate item id '{item_id}'.")
                seen_ids.add(item_id)
            errors.extend(audit_item(item, expected_lic))

    return errors


def sync_usda(repo_root: Path) -> int:
    """Refresh USDA CC0 entries in place using USDA_FDC_API_KEY (or DEMO_KEY)."""
    api_key = os.environ.get("USDA_FDC_API_KEY") or "DEMO_KEY"
    updated = 0
    for filename in ("usda_cc0_toppings.json", "usda_cc0_dough_ingredients.json"):
        path = repo_root / "data" / filename
        payload = json.loads(path.read_text(encoding="utf-8"))
        changed = False
        for item in payload["items"]:
            fdc_num = item["fdcId"].replace("FDC-", "", 1)
            url = f"https://api.nal.usda.gov/fdc/v1/food/{urllib.parse.quote(fdc_num)}?api_key={urllib.parse.quote(api_key)}"
            req = urllib.request.Request(url, headers={"User-Agent": "doughscale-food-data/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            nutrients = {}
            for entry in data.get("foodNutrients", []):
                num = (entry.get("nutrient") or {}).get("number")
                amt = entry.get("amount")
                if num is not None and isinstance(amt, (int, float)):
                    nutrients[str(num)] = float(amt)
            mapping = {
                "208": "kcalPer100g",
                "203": "proteinPer100g",
                "205": "carbsPer100g",
                "291": "fiberPer100g",
                "204": "fatPer100g",
                "307": "sodiumMgPer100g",
            }
            for n_code, field in mapping.items():
                if n_code in nutrients and round(nutrients[n_code], 2) != round(float(item[field]), 2):
                    item[field] = round(nutrients[n_code], 2)
                    changed = True
                    updated += 1
        if changed:
            payload["items"].sort(key=lambda x: x["id"])
            path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return updated


def sync_off(repo_root: Path) -> int:
    """Fetch a minimal pizza-ingredient extract from Open Food Facts (ODbL-1.0)."""
    url = (
        "https://world.openfoodfacts.org/api/v2/search?"
        + urllib.parse.urlencode(
            {
                "categories_tags": "en:pizza-dough,en:mozzarella",
                "page_size": "25",
                "fields": "code,product_name,nutriments",
            }
        )
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "DoughScaleFoodData/1.0 (https://github.com/soothmark/doughscale-food-data)"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    items: list[dict[str, Any]] = []
    for p in data.get("products", []):
        code = str(p.get("code") or "").strip()
        name = str(p.get("product_name") or "").strip()
        nut = p.get("nutriments") or {}
        if not code or not name:
            continue
        kcal = nut.get("energy-kcal_100g")
        protein = nut.get("proteins_100g")
        carbs = nut.get("carbohydrates_100g")
        fiber = nut.get("fiber_100g", 0.0)
        fat = nut.get("fat_100g")
        sodium_g = nut.get("sodium_100g")
        if any(v is None for v in (kcal, protein, carbs, fat, sodium_g)):
            continue
        candidate = {
            "id": f"off_{code}",
            "code": code,
            "name": name,
            "source": "Open Food Facts",
            "license": "ODbL-1.0",
            "kcalPer100g": round(float(kcal), 2),
            "proteinPer100g": round(float(protein), 2),
            "carbsPer100g": round(float(carbs), 2),
            "fiberPer100g": round(float(fiber), 2),
            "fatPer100g": round(float(fat), 2),
            "sodiumMgPer100g": round(float(sodium_g) * 1000.0, 2),
        }
        if not audit_item(candidate, "ODbL-1.0"):
            items.append(candidate)
    items.sort(key=lambda x: x["id"])
    path = repo_root / "data" / "off_pizza_extract.json"
    payload = {
        "schemaVersion": 1,
        "dataset": "off_pizza_extract",
        "license": "ODbL-1.0",
        "source": "Open Food Facts",
        "attribution": "Open Food Facts contributors (https://world.openfoodfacts.org)",
        "notes": "Refreshed monthly via scripts/sync_food_data.py --sync-off under ODbL-1.0 §4.5–4.7.",
        "items": items,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return len(items)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DoughScale open food-data sync & audit tool.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--sync-usda", action="store_true", help="Refresh USDA FDC CC0 datasets.")
    parser.add_argument("--sync-off", action="store_true", help="Refresh Open Food Facts ODbL extract.")
    parser.add_argument("--audit", action="store_true", help="Run offline schema, license & Atwater audit.")
    args = parser.parse_args(argv)

    if not (args.sync_usda or args.sync_off or args.audit):
        parser.error("Specify at least one of --audit, --sync-usda, or --sync-off.")

    if args.sync_usda:
        changes = sync_usda(args.root)
        print(f"sync-usda: updated {changes} field(s)")
    if args.sync_off:
        count = sync_off(args.root)
        print(f"sync-off: wrote {count} audited OFF record(s)")

    errors = audit_repo(args.root)
    if errors:
        print("AUDIT FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("AUDIT PASS: schema, ODbL-1.0/CC0 notices, and fiber-adjusted Atwater ±15% verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
