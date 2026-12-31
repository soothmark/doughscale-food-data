# DoughScale Food Data (`soothmark/doughscale-food-data`)

Public open-data nutrition repository backing **DoughScale** (`com.soothmark.doughscale`).

This repository exists to keep **ODbL-1.0** share-alike obligations cleanly isolated from DoughScale's proprietary app codebase while giving bakers transparent, auditable nutrition provenance.

## Licensing & Attribution (ODbL §4.5–4.7)

- **Repository Database License:** [Open Database License (ODbL) v1.0](LICENSE-ODbL-1.0.txt) (`ODbL-1.0`).
- **Open Food Facts (`data/off_pizza_extract.json`):** Contains data derived from **Open Food Facts**, made available under the **Open Database License (ODbL-1.0)** by **Open Food Facts contributors** (`https://world.openfoodfacts.org`). Any adapted or derived database extracted from Open Food Facts is published openly in this repository per **ODbL §4.5–4.7** (notice, attribution, and share-alike).
- **USDA FoodData Central (`data/usda_cc0_toppings.json`, `data/usda_cc0_dough_ingredients.json`):** Derived from **USDA FoodData Central** (SR Legacy and Survey / FNDDS), released into the public domain under **CC0-1.0** (`https://fdc.nal.usda.gov`).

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

# Optional live refresh (uses USDA_FDC_API_KEY env var if set, else DEMO_KEY)
python3 scripts/sync_food_data.py --sync-usda --audit
python3 scripts/sync_food_data.py --sync-off --audit
```

## Automated Workflows

- **`.github/workflows/ci.yml`:** Runs `--audit` and unit tests on every push and pull request.
- **`.github/workflows/monthly-sync.yml`:** Runs monthly (`0 6 1 * *` UTC) and on manual dispatch; opens a PR with updated JSON if upstream data changes and `--audit` passes.
