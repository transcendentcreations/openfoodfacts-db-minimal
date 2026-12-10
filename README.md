# Open Food Facts, minimal

Open Food Facts trimmed to what a barcode scan needs: one small SQLite file that answers
"what is this product and what is in 100 g of it" on the device, so the barcode does not
have to be sent anywhere. Built for [Yum! Calorie Tracker](https://apps.apple.com/app/apple-store/id6840245861?pt=96030019&ct=github-barcode-pack&mt=8) on the App Store; usable by anyone.

## What is in it

`world.sqlite` is the pack; `ingredients.sqlite` is an optional extra. Both are keyed by the
barcode as a number. The exact layout is described at the top of `build.py`.

| File | Per product | Products |
|---|---|---|
| `world.sqlite` | name, first brand, serving in grams, eight values per 100 g (energy, protein, carbohydrate, sugars, fat, saturated fat, fibre, salt), declared allergens, "may contain" traces, additives | about 3.4 million |
| `ingredients.sqlite` | the ingredient list as printed on the pack | see the manifest |

`world.sqlite` holds a product when it has a barcode of 8 to 14 digits, a name and an energy
value. `ingredients.sqlite` holds every product with a barcode, a name and an ingredient
list. Everything else in the export (images, categories, labels, scores, who edited what) is
left out.

### Format 3, the block pack (the default)

`world.sqlite` is one SQLite file that is both the download and the file on the phone: no
`.xz` on top, nothing to unpack. The products are sorted by barcode, 1,024 to a block; each
block is stored column by column and compressed on its own with LZMA, so a lookup reads and
decompresses one block of about 20 KB. Tables: `blocks`, `bounds` (the first barcode of each
block), `additive`, `meta`, and `names`.

`names` is a full-text index (FTS5, contentless, no phrase or position data) over
"brand name" of every product, for finding a product by what it is called. Its rowid is the
product's position in barcode order, so a hit leads straight to its block. A product that has
been scanned on Open Food Facts carries a popularity word (`zzp1` to `zzp3`) in the index and a
4-bit popularity (the bit length of its scan count) in its block, so a search can ask for the
most scanned first and rank by it. `manifest.json` says `"format": 3`, `"layout": "blocks"` and
`"nameIndex": true`; its file is `world.sqlite`, and `downloadBytes` equals `installedBytes`.
`--name-index scanned` indexes only the products with a valid GTIN check digit and at least one
scan (about 1.35 million), which makes the file smaller; the reader needs no change.
Measured on the export of 2026-11-27: 95.3 MB, against 79.2 MB to download and 208.5 MB installed
in format 2.

The values for a barcode are the same as in format 2: `verify.py` compares a format 3 file
with a format 2 file row by row.

### Size: where the bytes are, and what would cut them

Every product in the pack has a calorie value: `build.py` skips a row with neither kcal nor kJ
(and has since format 1), so there are no calorie-less products to drop. An explicit 0 kcal
(water, diet drinks) is kept.

Measured on the export of 2026-11-27 (format 3, 95.3 MB, 3,437,047 products) with the scripts in
`scripts/size/`, which decode a pack back into `build.py`'s stage and rebuild it with the same block
writer, so the sizes are real (re-encoding the file unchanged gives the same 95.3 MB):

| Part | MB |
|---|---|
| Names in the blocks | 28.6 |
| Name index (`names`) | 26.4 |
| Nutrients (8 values) | 22.7 |
| Brands | 6.1 |
| Barcodes | 5.0 |
| Allergens, traces, additives | 2.7 |
| Servings | 2.0 |
| Popularity, flags | 1.9 |

(Sections compressed one at a time; together in a block they come to 66.4 MB.) Yum reads and shows
every one of these fields at the detail stored: nutrients to a tenth of a gram, the additives by
E-number with their names, the popularity for ranking a name search.

| Variant | Products | MB |
|---|---|---|
| Today's build (the sanity filter of `checked`) | 3,422,234 | 94.9 |
| + nutrients stored one column per nutrient (needs a reader change) | 3,422,234 | 94.8 |
| + number-only words left out of the name index | 3,422,234 | 94.5 |
| without barcodes whose check digit is wrong (a camera cannot scan them; name search loses them) | 3,357,543 | 92.9 |
| without never-scanned products missing protein, carbohydrate or fat | 3,369,965 | 93.5 |
| without never-scanned products that have no brand | 2,662,124 | 78.0 |
| scanned products only | 1,354,989 | 40.8 |

The size follows the number of products, not the detail per product: the field cuts that lose
nothing Yum uses are worth 0.1 to 0.4 MB each. `scripts/size/check.py` confirms that every product a
variant keeps reads back with every field identical.

### Format 2, the table pack

`python3 -I build.py ... --format 2` writes the older layout: `food(code, name, brand, grams,
n, allergens, traces, additives)`, shipped as `world.sqlite.xz` (unpacks to about 208 MB).
Apps that read only formats 1 and 2 cannot open a format 3 pack.

**Read this before relying on it.** Open Food Facts is filled in by volunteers. A product
with no allergen or trace listed has not been declared free of it: most products simply have
nothing entered. Do not use this data to tell anyone a food is safe for an allergy.

## Getting it

Each release carries `world.sqlite` (format 3; in format 2, `world.sqlite.xz`),
`ingredients.sqlite.xz` and `manifest.json`, which gives the export day and, for every file,
the product count, the sizes and the SHA-256.

The newest is always at
`https://github.com/transcendentcreations/openfoodfacts-db-minimal/releases/latest/download/manifest.json`.

## How it is built

`.github/workflows/build.yml` runs once a week, on Mondays: it downloads the current Open Food Facts
export, runs `build.py`, and publishes a release named after the export's day. Only the two
newest releases are kept; older ones and their tags are deleted by the same run. To build it
yourself:

**Apple-hosted copy.** When the repository variable `APPLE_HOSTED_PACK` is `on`, a second job on a macOS 26
runner packages each new pack with Apple's `ba-package` (`scripts/apple_asset_pack.sh`) and uploads it to App
Store Connect with `altool` as a new version of the asset pack `BarcodePack`. It needs the environment
`app-store-connect` with the secrets `ASC_KEY_ID`, `ASC_ISSUER_ID` and `ASC_PRIVATE_KEY`. An upload changes no
phone: a person selects the version in App Store Connect and submits it for review. "Run workflow" with
"Upload the newest published pack" sends the current pack without building a new one.

```
curl -L -o products.csv.gz https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz
python3 -I build.py products.csv.gz out 2026-11-23            # format 3
python3 -I build.py products.csv.gz out2 2026-11-23 --format 2   # the older table pack
python3 -I verify.py out/world.sqlite out2/world.sqlite          # same values for every barcode
```

## Licence

Two things are in this repository, under two licences. `LICENSE.md` has both.

- **The database** (every release's `world.sqlite`) is made from
  [Open Food Facts](https://world.openfoodfacts.org) and is made available under the
  [Open Database License 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Individual
  contents are under the
  [Database Contents License](https://opendatacommons.org/licenses/dbcl/1-0/).
  © Open Food Facts contributors. If you use it, keep that attribution and offer anything
  you derive from it under the same licence.
- **The code** (`build.py`, the workflow) is under the MIT License.
