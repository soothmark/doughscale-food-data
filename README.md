# DoughScale Food Data (`soothmark/doughscale-food-data`)

Public open-data nutrition repository backing **DoughScale** (`com.soothmark.doughscale`).

This repository keeps **ODbL-1.0** share-alike database obligations cleanly isolated from DoughScale's proprietary app codebase while giving bakers transparent, auditable nutrition provenance.

## Licensing & Attribution

### Database License (`data/`) — ODbL-1.0
- **Data files under `data/`:** Licensed under the [Open Data Commons Open Database License (ODbL) v1.0](LICENSE-ODbL-1.0.txt) (`https://opendatacommons.org/licenses/odbl/1-0/`).
- **Open Food Facts (`data/off_pizza_extract.json`):** Contains data made available from the Open Database of **Open Food Facts** by **Open Food Facts contributors** (`https://world.openfoodfacts.org`) under **ODbL-1.0**:
  - **Notices & Attribution (ODbL §4.2–4.3):** Every distribution retains source, copyright, and license notices pointing to `https://opendatacommons.org/licenses/odbl/1-0/`.
  - **Share-Alike (ODbL §4.4):** Any adapted or derivative database built from Open Food Facts is offered publicly here under ODbL-1.0.
  - **Limits of Share-Alike (ODbL §4.5):** Separate Collective Databases and Produced Works (such as rendered UI screens) remain outside database share-alike when properly separated.
  - **Access to Derivative Databases (ODbL §4.6):** Machine-readable JSON datasets and the exact alteration scripts are published openly in this repository.
  - **Technological Measures & Parallel Distribution (ODbL §4.7):** No DRM restricts access to this open database.
- **Downstream App Obligation:** If and when the DoughScale mobile app surfaces Open Food Facts rows from `off_pizza_extract.json`, the app's About/Credits & Nutrition screen must display the ODbL §4.3 notice linking to `https://opendatacommons.org/licenses/odbl/1-0/` and credit **Open Food Facts contributors**, without imposing technical restrictions beyond parallel distribution (§4.7(b)).
- **USDA FoodData Central (`data/usda_cc0_toppings.json`, `data/usda_cc0_dough_ingredients.json`):** Derived from **USDA FoodData Central** (SR Legacy and Survey / FNDDS), released into the public domain under **CC0-1.0** (`https://fdc.nal.usda.gov`).

### Code License (`scripts/`, `tests/`) — MIT
Per **ODbL §2.3(a)**, computer programs are excluded from the Database License. All Python scripts and tests in `scripts/` and `tests/` are licensed separately under the [MIT License](LICENSE-MIT.txt).

> Never commit NCC, Nutrition Coordinating Center, MacroFactor, Flavor Bible, or other proprietary food databases to this repository.

## Datasets (`schemaVersion: 1`)

| File | Source | License | Contents |
|---|---|---|---|
| `data/usda_cc0_toppings.json` | USDA FoodData Central | `CC0-1.0` | 19 curated pizza toppings across sauce, cheese, protein, vegetable, and finisher categories |
| `data/usda_cc0_dough_ingredients.json` | USDA FoodData Central | `CC0-1.0` | 6 baseline dough ingredients (bread flour, olive oil, sugar, salt, active/instant dry yeast, fresh yeast) |
| `data/off_pizza_extract.json` | Open Food Facts | `ODbL-1.0` | Pizza-ingredient ODbL extract manifest refreshed monthly by `monthly-sync.yml` |

Every nutrient record carries `source`, `fdcId` (or OFF barcode `code`), `license`, `fiberPer100g`, and `attributionNote`, and must pass fiber-adjusted Atwater validation:

```
4 * protein + 4 * (carbs - fiber) + 2 * fiber + 9 * fat ≈ kcal  (±15%)
```

## Local Audit & Sync

```bash
# Offline schema, license, attribution, and Atwater ±15% audit
python3 scripts/sync_food_data.py --audit

# Run unit tests
python3 -m unittest discover -s tests -v

# Optional live refresh (passes USDA_FDC_API_KEY via X-Api-Key header; DEMO_KEY fallback)
python3 scripts/sync_food_data.py --sync-usda --audit
python3 scripts/sync_food_data.py --sync-off --audit
```

## Automated Workflows

- **`.github/workflows/ci.yml`:** Runs `--audit` and unit tests on every push and pull request (`concurrency` + `timeout-minutes`).
- **`.github/workflows/monthly-sync.yml`:** Runs monthly (`0 6 1 * *` UTC) and on manual dispatch; runs `--sync-usda --sync-off --audit` + `unittest`, and updates/opens a rolling PR if `data/` changed.
