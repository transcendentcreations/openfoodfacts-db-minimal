# Open Food Facts, minimal

Open Food Facts trimmed to what a barcode scan needs: one small SQLite file that answers
"what is this product and what is in 100 g of it" on the device, so the barcode does not
have to be sent anywhere. Built for the Yum app; usable by anyone.

## What is in it

One SQLite file, `world.sqlite`, with one row per barcode: the name, the first brand, the
serving in grams, and eight values per 100 g (energy, protein, carbohydrate, sugars, fat,
saturated fat, fibre, salt). About 3.4 million products and about 54 bytes each. The exact
layout is described at the top of `build.py`.

A product is kept when it has a barcode of 8 to 14 digits, a name and an energy value.
Everything else in the export (ingredients, images, labels, scores, who edited what) is left
out.

## Getting it

Each release carries two files:

- `world.sqlite.xz`: the database, compressed.
- `manifest.json`: the export day, the product count, the sizes and the SHA-256 of the file.

The newest is always at
`https://github.com/transcendentcreations/openfoodfacts-db-minimal/releases/latest/download/manifest.json`.

## How it is built

`.github/workflows/build.yml` runs once a month: it downloads the current Open Food Facts
export, runs `build.py`, and publishes a release named after the export's day. To build it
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
