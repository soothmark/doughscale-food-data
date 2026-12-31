#!/usr/bin/env python3
"""Zero-secret nutrition dataset auditor and monthly sync CLI for DoughScale."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

REQUIRED_LICENSE_FILE = "LICENSE-ODbL-1.0.txt"
REQUIRED_CODE_LICENSE_FILE = "LICENSE-MIT.txt"
ODBL_URI = "https://opendatacommons.org/licenses/odbl/1-0/"
ODBL_TEXT_MARKERS = (
    "Open Database License",
    "4.2",
    "4.3",
    "4.4",
    "4.6",
)
REQUIRED_README_PHRASES = (
    "ODbL-1.0",
    ODBL_URI,
    "§4.2–4.3",
    "§4.4",
    "§4.6",
    "§4.7",
    "Open Food Facts contributors",
    "USDA FoodData Central",
    "CC0-1.0",
    "LICENSE-MIT.txt",
)
NUTRIENT_KEYS = (
    "kcalPer100g",
    "proteinPer100g",
    "carbsPer100g",
    "fiberPer100g",
    "fatPer100g",
    "sodiumMgPer100g",
)
USDA_NUTRIENT_MAP: dict[str, tuple[str, str]] = {
    "208": ("kcalPer100g", "kcal"),
    "203": ("proteinPer100g", "g"),
    "205": ("carbsPer100g", "g"),
    "291": ("fiberPer100g", "g"),
    "204": ("fatPer100g", "g"),
    "307": ("sodiumMgPer100g", "mg"),
}
FDC_ID_RE = re.compile(r"^FDC-\d+$")
OFF_CATEGORIES = ("en:pizza-dough", "en:mozzarella")
ATWATER_TOLERANCE = 0.15


def _is_valid_non_negative_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and value >= 0.0


def _parse_non_negative_float(value: Any) -> float | None:
    """Strictly parse a finite non-negative float, rejecting bool/invalid."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            fval = float(text)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(fval) or fval < 0.0:
        return None
    return fval


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            tmp_file.write(content)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _http_json_with_retry(
    req: urllib.request.Request,
    *,
    timeout: int = 25,
    max_retries: int = 3,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Perform an HTTP request returning parsed JSON with 429/5xx backoff."""
    for attempt in range(max_retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            retryable = exc.code == 429 or 500 <= exc.code <= 599
            if not retryable or attempt >= max_retries:
                raise RuntimeError(f"HTTP {exc.code} during request to {req.host}") from None
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            delay = min(30.0, float(retry_after)) if (retry_after and retry_after.isdigit()) else float(2**attempt)
            sleep_fn(delay)
    raise RuntimeError("Exhausted HTTP retry loop.")


def audit_item(item: dict[str, Any], dataset_license: str) -> list[str]:
    """Validate one nutrition entry and return a list of error strings."""
    if not isinstance(item, dict):
        return ["Item must be a JSON object."]

    errors: list[str] = []
    item_id = item.get("id")
    if not isinstance(item_id, str) or not item_id.strip():
        return ["Item missing non-blank 'id'."]

    for key in ("name", "source", "license", "attributionNote"):
        val = item.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{item_id}: missing non-blank '{key}'.")

    if item.get("license") != dataset_license:
        errors.append(
            f"{item_id}: license '{item.get('license')}' != dataset '{dataset_license}'."
        )

    if dataset_license == "CC0-1.0":
        fdc_id = item.get("fdcId")
        if not isinstance(fdc_id, str) or not FDC_ID_RE.fullmatch(fdc_id):
            errors.append(f"{item_id}: CC0 item must declare valid 'fdcId' matching FDC-<digits>.")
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


def _audit_payload(filename: str, payload: Any, expected_lic: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return [f"data/{filename}: JSON root must be an object."]
    sv = payload.get("schemaVersion")
    if isinstance(sv, bool) or sv != 1:
        errors.append(f"data/{filename}: unsupported schemaVersion {sv!r}.")
    if payload.get("license") != expected_lic:
        errors.append(f"data/{filename}: expected license '{expected_lic}', got '{payload.get('license')}'.")
    if expected_lic == "ODbL-1.0" and "Open Food Facts contributors" not in str(payload.get("attribution", "")):
        errors.append(f"data/{filename}: missing Open Food Facts contributors attribution.")
    items = payload.get("items")
    if not isinstance(items, list):
        errors.append(f"data/{filename}: 'items' must be a list.")
        return errors
    if expected_lic == "CC0-1.0" and not items:
        errors.append(f"data/{filename}: USDA CC0 dataset must not be empty.")
        return errors
    seen_ids: set[str] = set()
    seen_codes: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            errors.append(f"data/{filename}: item must be an object.")
            continue
        item_id = item.get("id")
        if isinstance(item_id, str):
            if item_id in seen_ids:
                errors.append(f"data/{filename}: duplicate item id '{item_id}'.")
            seen_ids.add(item_id)
        if expected_lic == "ODbL-1.0":
            code = item.get("code")
            if isinstance(code, str) and code.strip():
                if code in seen_codes:
                    errors.append(f"data/{filename}: duplicate OFF barcode '{code}'.")
                seen_codes.add(code)
        errors.extend(audit_item(item, expected_lic))
    return errors


def audit_repo(repo_root: Path) -> list[str]:
    """Audit license files, ODbL/CC0 README notices, and all data/*.json files."""
    errors: list[str] = []

    license_path = repo_root / REQUIRED_LICENSE_FILE
    if not license_path.is_file() or license_path.stat().st_size < 1000:
        errors.append(f"Missing or truncated {REQUIRED_LICENSE_FILE}.")
    else:
        lic_text = license_path.read_text(encoding="utf-8", errors="ignore")
        for marker in ODBL_TEXT_MARKERS:
            if marker not in lic_text:
                errors.append(f"{REQUIRED_LICENSE_FILE} missing expected ODbL marker: '{marker}'.")

    code_license_path = repo_root / REQUIRED_CODE_LICENSE_FILE
    if not code_license_path.is_file() or "MIT License" not in code_license_path.read_text(encoding="utf-8", errors="ignore"):
        errors.append(f"Missing or invalid {REQUIRED_CODE_LICENSE_FILE}.")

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
        errors.extend(_audit_payload(filename, payload, expected_lic))

    return errors


def sync_usda(
    repo_root: Path,
    *,
    fetch_fn: Callable[[urllib.request.Request], Any] = _http_json_with_retry,
) -> int:
    """Refresh USDA CC0 entries in batches via X-Api-Key header and atomic writes."""
    api_key = os.environ.get("USDA_FDC_API_KEY") or "DEMO_KEY"
    filenames = ("usda_cc0_toppings.json", "usda_cc0_dough_ingredients.json")
    payloads: dict[str, dict[str, Any]] = {}
    fdc_ids_needed: list[int] = []
    seen_fdc: set[int] = set()

    for filename in filenames:
        path = repo_root / "data" / filename
        payload = json.loads(path.read_text(encoding="utf-8"))
        payloads[filename] = payload
        for item in payload["items"]:
            fdc_num = int(item["fdcId"].replace("FDC-", "", 1))
            if fdc_num not in seen_fdc:
                seen_fdc.add(fdc_num)
                fdc_ids_needed.append(fdc_num)

    fetched_by_id: dict[int, dict[str, Any]] = {}
    for start in range(0, len(fdc_ids_needed), 20):
        chunk = fdc_ids_needed[start : start + 20]
        req = urllib.request.Request(
            "https://api.nal.usda.gov/fdc/v1/foods",
            data=json.dumps({"fdcIds": chunk, "format": "abridged"}).encode("utf-8"),
            method="POST",
            headers={
                "X-Api-Key": api_key,
                "Content-Type": "application/json",
                "User-Agent": "doughscale-food-data/1.0",
            },
        )
        foods = fetch_fn(req)
        if not isinstance(foods, list):
            raise RuntimeError("USDA batch endpoint returned unexpected non-list response.")
        for food in foods:
            if isinstance(food, dict) and isinstance(food.get("fdcId"), int):
                fetched_by_id[food["fdcId"]] = food

    updated = 0
    staged_writes: dict[str, dict[str, Any]] = {}
    for filename, payload in payloads.items():
        changed = False
        for item in payload["items"]:
            fdc_num = int(item["fdcId"].replace("FDC-", "", 1))
            food = fetched_by_id.get(fdc_num)
            if not food:
                continue
            nutrients: dict[str, float] = {}
            for entry in food.get("foodNutrients", []):
                if not isinstance(entry, dict):
                    continue
                n_obj = entry.get("nutrient") or {}
                num = str(n_obj.get("number") if "number" in n_obj else entry.get("number", ""))
                unit = str(n_obj.get("unitName") if "unitName" in n_obj else entry.get("unitName", "")).lower()
                amt = entry.get("amount")
                if num in USDA_NUTRIENT_MAP and unit == USDA_NUTRIENT_MAP[num][1] and _is_valid_non_negative_number(amt):
                    nutrients[num] = float(amt)
            for n_code, (field, _) in USDA_NUTRIENT_MAP.items():
                if n_code in nutrients and round(nutrients[n_code], 2) != round(float(item[field]), 2):
                    item[field] = round(nutrients[n_code], 2)
                    changed = True
                    updated += 1
        if changed:
            payload["items"].sort(key=lambda x: x["id"])
            errs = _audit_payload(filename, payload, "CC0-1.0")
            if errs:
                raise RuntimeError(f"Refusing to write invalid USDA update for {filename}: {errs}")
            staged_writes[filename] = payload

    for filename, payload in staged_writes.items():
        _atomic_write_json(repo_root / "data" / filename, payload)
    return updated


def sync_off(
    repo_root: Path,
    *,
    fetch_fn: Callable[[urllib.request.Request], Any] = _http_json_with_retry,
) -> int:
    """Fetch pizza-ingredient extracts from Open Food Facts (ODbL-1.0) safely."""
    seen_codes: set[str] = set()
    items: list[dict[str, Any]] = []

    for cat in OFF_CATEGORIES:
        url = (
            "https://world.openfoodfacts.org/api/v2/search?"
            + urllib.parse.urlencode(
                {
                    "categories_tags": cat,
                    "page_size": "25",
                    "fields": "code,product_name,nutriments",
                }
            )
        )
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "DoughScaleFoodData/1.0 (https://github.com/soothmark/doughscale-food-data)"},
        )
        data = fetch_fn(req)
        if not isinstance(data, dict):
            continue
        for p in data.get("products", []):
            if not isinstance(p, dict):
                continue
            code = str(p.get("code") or "").strip()
            name = str(p.get("product_name") or "").strip()
            nut = p.get("nutriments") or {}
            if not code or not name or code in seen_codes or not isinstance(nut, dict):
                continue
            kcal = _parse_non_negative_float(nut.get("energy-kcal_100g"))
            protein = _parse_non_negative_float(nut.get("proteins_100g"))
            carbs = _parse_non_negative_float(nut.get("carbohydrates_100g"))
            fat = _parse_non_negative_float(nut.get("fat_100g"))
            raw_fiber = nut.get("fiber_100g")
            fiber = 0.0 if raw_fiber is None else _parse_non_negative_float(raw_fiber)
            sodium_g = _parse_non_negative_float(nut.get("sodium_100g"))
            if sodium_g is None:
                salt_g = _parse_non_negative_float(nut.get("salt_100g"))
                if salt_g is not None:
                    sodium_g = salt_g / 2.5
            if any(v is None for v in (kcal, protein, carbs, fiber, fat, sodium_g)):
                continue
            candidate = {
                "id": f"off_{code}",
                "code": code,
                "name": name,
                "source": "Open Food Facts",
                "license": "ODbL-1.0",
                "attributionNote": f"Open Food Facts contributors (ODbL-1.0, category={cat}, code={code}).",
                "kcalPer100g": round(kcal, 2),
                "proteinPer100g": round(protein, 2),
                "carbsPer100g": round(carbs, 2),
                "fiberPer100g": round(fiber, 2),
                "fatPer100g": round(fat, 2),
                "sodiumMgPer100g": round(sodium_g * 1000.0, 2),
            }
            if not audit_item(candidate, "ODbL-1.0"):
                seen_codes.add(code)
                items.append(candidate)

    if not items:
        raise RuntimeError("Open Food Facts sync returned 0 valid audited items; refusing to overwrite extract.")

    items.sort(key=lambda x: x["id"])
    payload = {
        "schemaVersion": 1,
        "dataset": "off_pizza_extract",
        "license": "ODbL-1.0",
        "source": "Open Food Facts",
        "attribution": "Open Food Facts contributors (https://world.openfoodfacts.org)",
        "notes": "Refreshed monthly via scripts/sync_food_data.py --sync-off under ODbL-1.0 (§4.2–4.7).",
        "items": items,
    }
    errs = _audit_payload("off_pizza_extract.json", payload, "ODbL-1.0")
    if errs:
        raise RuntimeError(f"Refusing to write invalid OFF extract: {errs}")
    _atomic_write_json(repo_root / "data" / "off_pizza_extract.json", payload)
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

    print("AUDIT PASS: schema, ODbL-1.0/CC0/MIT notices, and fiber-adjusted Atwater ±15% verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
