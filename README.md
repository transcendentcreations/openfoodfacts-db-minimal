# Open Food Facts, minimal

Open Food Facts trimmed to what a barcode scan needs: one small SQLite file that answers
"what is this product and what is in 100 g of it" on the device, so the barcode does not
have to be sent anywhere. Built for [Yum! Calorie Tracker](https://apps.apple.com/app/apple-store/id6840245861?pt=96030019&ct=github-barcode-pack&mt=8) on the App Store; usable by anyone.

## What is in it

Two SQLite files, both keyed by the barcode as a number. The exact layout is described at
the top of `build.py`.

| File | Per product | Products |
|---|---|---|
| `world.sqlite` | name, first brand, serving in grams, eight values per 100 g (energy, protein, carbohydrate, sugars, fat, saturated fat, fibre, salt), declared allergens, "may contain" traces, additives | about 3.4 million |
| `ingredients.sqlite` | the ingredient list as printed on the pack | see the manifest |

`world.sqlite` holds a product when it has a barcode of 8 to 14 digits, a name and an energy
value. `ingredients.sqlite` holds every product with a barcode, a name and an ingredient
list. Everything else in the export (images, categories, labels, scores, who edited what) is
left out.

Allergens and traces are kept as the fourteen allergens of EU labelling law, one bit each;
the free text the export carries beside them is dropped. Additives are E-numbers, with their
English names in a small table.

**Read this before relying on it.** Open Food Facts is filled in by volunteers. A product
with no allergen or trace listed has not been declared free of it: most products simply have
nothing entered. Do not use this data to tell anyone a food is safe for an allergy.

## Getting it

Each release carries the two files compressed (`.sqlite.xz`) and `manifest.json`, which
gives the export day and, for every file, the product count, the sizes and the SHA-256.

The newest is always at
`https://github.com/transcendentcreations/openfoodfacts-db-minimal/releases/latest/download/manifest.json`.

## How it is built

`.github/workflows/build.yml` runs once a week, on Mondays: it downloads the current Open Food Facts
export, runs `build.py`, and publishes a release named after the export's day. Only the two
newest releases are kept; older ones and their tags are deleted by the same run. To build it
yourself:

```
curl -L -o products.csv.gz https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz
python3 -I build.py products.csv.gz out 2026-11-23
```

## Licence

Two things are in this repository, under two licences. `LICENSE.md` has both.

- **The database** (every release's `world.sqlite.xz`) is made from
  [Open Food Facts](https://world.openfoodfacts.org) and is made available under the
  [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Individual
  contents are under the
  [Database Contents License](https://opendatacommons.org/licenses/dbcl/1-0/).
  © Open Food Facts contributors. If you use it, keep that attribution and offer anything
  you derive from it under the same licence.
- **The code** (`build.py`, the workflow) is under the MIT License.
