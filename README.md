# Yum barcode pack

The offline barcode database of the Yum app: Open Food Facts, trimmed to what a barcode scan
needs. With it on the phone a scan is answered there, and the barcode is not sent anywhere.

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
`https://github.com/transcendentcreations/yum-barcodes/releases/latest/download/manifest.json`.

## How it is built

`.github/workflows/build.yml` runs once a month: it downloads the current Open Food Facts
export, runs `build.py`, and publishes a release named after the export's day. To build it
yourself:

```
curl -L -o products.csv.gz https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz
python3 -I build.py products.csv.gz out 2026-11-23
```

## Licence

The database is made from [Open Food Facts](https://world.openfoodfacts.org) and is made
available under the [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
Individual contents are under the
[Database Contents License](https://opendatacommons.org/licenses/dbcl/1-0/).
© Open Food Facts contributors.

If you use this database, keep that attribution and offer anything you derive from it under
the same licence.
