#!/usr/bin/env python3
"""Builds the minimal Open Food Facts database from the CSV export.

    python3 -I build.py <products.csv.gz> <out dir> <export day, YYYY-MM-DD>

Writes into <out dir>, each as a SQLite file and its .xz:
    world          the main pack: what a barcode scan needs
    ingredients    the ingredient list as printed, per barcode
and manifest.json: the day, the counts, the sizes and the SHA-256 of every file.

world.sqlite
    Kept per product: barcode, name (80 characters at most), first brand,
    serving in grams, eight values per 100 g, the allergens it declares, the
    "may contain" traces and the additives. A row needs a barcode of 8 to 14
    digits, a name and an energy value.

    food(code INTEGER PRIMARY KEY, name, brand, grams INTEGER, n BLOB,
         allergens INTEGER, traces INTEGER, additives BLOB)
      code       the barcode as a number
      n          one presence byte (bit 0 energy, 1 protein, 2 carbohydrate,
                 3 sugars, 4 fat, 5 saturated fat, 6 fibre, 7 salt), then one
                 varint per value present: energy in whole kcal, the rest in
                 tenths of a gram
      allergens  a bit per allergen, in the order of meta 'allergens';
                 NULL when the product names none
      traces     the same bits, for "may contain"
      additives  varints, each an id in the table `additive`; NULL when none
    additive(id INTEGER PRIMARY KEY, code, name)   "E330", "Citric acid"
    meta(key, value)

    Only the fourteen allergens of EU labelling law are kept; the export's
    free text beside them is dropped.

ingredients.sqlite
    ingredients(code INTEGER PRIMARY KEY, text): as on the pack, in the
    language it was entered in, 2,000 characters at most. Every product with
    a barcode and a name, with or without nutrition.

Open Food Facts is filled in by volunteers: a product with no allergen or
trace listed has not been declared free of it.

The export is untrusted input: fields are parsed defensively and nothing in
it is executed. Standard library only.
"""
import csv
import gzip
import hashlib
import json
import lzma
import os
import sqlite3
import sys

FORMAT = 2
csv.field_size_limit(1 << 26)

# column in the export, upper bound per 100 g; the order is the blob's bit order
NUTRIENTS = [
    ("energy-kcal_100g", 900), ("proteins_100g", 100), ("carbohydrates_100g", 100), ("sugars_100g", 100),
    ("fat_100g", 100), ("saturated-fat_100g", 100), ("fiber_100g", 100), ("salt_100g", 100),
]


# The fourteen allergens of EU food labelling, as Open Food Facts tags them.
# The position is the bit in `traces` and in the allergens file. Append only.
ALLERGENS = [
    "en:gluten", "en:crustaceans", "en:eggs", "en:fish", "en:peanuts", "en:soybeans", "en:milk", "en:nuts",
    "en:celery", "en:mustard", "en:sesame-seeds", "en:sulphur-dioxide-and-sulphites", "en:lupin", "en:molluscs",
]
ALLERGEN_BIT = {tag: 1 << i for i, tag in enumerate(ALLERGENS)}


def allergen_mask(text):
    """The known allergens among comma-separated tags, as bits; None when there are none."""
    mask = 0
    for tag in text.split(","):
        mask |= ALLERGEN_BIT.get(tag.strip().lower(), 0)
    return mask or None


class Additives:
    """E-numbers by id, in the order they are first met, with the export's English names."""

    def __init__(self):
        self.ids = {}
        self.names = {}

    def learn(self, english):
        # "E330 - Citric acid,E322i - Lecithin"
        for part in english.split(","):
            code, _, name = part.partition(" - ")
            code = code.strip().lower()
            if code and name.strip() and code not in self.names:
                self.names[code] = name.strip()[:80]

    def blob(self, tags):
        out = bytearray()
        for tag in tags.split(","):
            tag = tag.strip().lower()
            if not tag.startswith("en:e") or len(tag) > 12:
                continue
            code = tag[3:]
            if code not in self.ids:
                self.ids[code] = len(self.ids) + 1
            out += varint(self.ids[code])
        return bytes(out) or None

    def rows(self):
        return [(i, "E" + code[1:], self.names.get(code)) for code, i in self.ids.items()]


def number(text, limit):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    if value != value or value < 0 or value > limit:
        return None
    return value


def varint(n):
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def packed(values):
    mask, body = 0, bytearray()
    for i, value in enumerate(values):
        if value is None:
            continue
        mask |= 1 << i
        body += varint(round(value) if i == 0 else round(value * 10))
    return bytes([mask]) + bytes(body)


def rows(source, additives):
    """Yields (kind, row) for every usable row of the export.

    kind "food": (code, name, brand, grams, blob, allergens, traces, additives)
    kind "ingredients": (code, text)
    """
    with gzip.open(source, "rt", encoding="utf-8", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(reader)
        index = {name: i for i, name in enumerate(header)}
        need = ["code", "product_name", "brands", "serving_quantity", "energy_100g", "allergens", "traces_tags",
                "additives_tags", "additives_en", "ingredients_text"] + [c for c, _ in NUTRIENTS]
        missing = [c for c in need if c not in index]
        if missing:
            sys.exit(f"the export has no column(s): {missing}")
        for row in reader:
            if len(row) < len(header):
                continue
            code = row[index["code"]].strip()
            if not code.isdigit() or not 8 <= len(code) <= 14:
                continue
            name = " ".join(row[index["product_name"]].split())[:80]
            if not name:
                continue
            code = int(code)

            text = " ".join(row[index["ingredients_text"]].split())[:2000]
            if text:
                yield "ingredients", (code, text)

            values = [number(row[index[column]], limit) for column, limit in NUTRIENTS]
            if values[0] is None:
                kilojoules = number(row[index["energy_100g"]], 3800)
                if kilojoules is not None:
                    values[0] = round(kilojoules / 4.184)
            if values[0] is None:
                continue
            brand = row[index["brands"]].split(",")[0].strip()[:40] or None
            grams = number(row[index["serving_quantity"]], 5000)
            additives.learn(row[index["additives_en"]])
            yield "food", (
                code, name, brand, None if grams is None else round(grams), packed(values),
                allergen_mask(row[index["allergens"]]), allergen_mask(row[index["traces_tags"]]), additives.blob(row[index["additives_tags"]]),
            )


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create(path, schema):
    for stale in (path, path + ".xz"):
        if os.path.exists(stale):
            os.remove(stale)
    db = sqlite3.connect(path)
    db.execute("PRAGMA page_size=4096")
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.execute(schema)
    return db


def finish(db, path, table, exported, extra_meta=()):
    """Writes the meta table, compacts and compresses; returns the file's manifest entry."""
    db.commit()
    count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany("INSERT INTO meta VALUES (?,?)", [
        ("format", str(FORMAT)), ("source", "Open Food Facts"), ("exported", exported),
        ("licence", "Open Database License (ODbL) 1.0"), ("attribution", "© Open Food Facts contributors"),
        ("products", str(count)), *extra_meta,
    ])
    db.commit()
    db.execute("VACUUM")
    db.close()
    with open(path, "rb") as plain, lzma.open(path + ".xz", "wb", preset=6) as compressed:
        for chunk in iter(lambda: plain.read(1 << 20), b""):
            compressed.write(chunk)
    return {
        "products": count,
        "file": os.path.basename(path) + ".xz",
        "downloadBytes": os.path.getsize(path + ".xz"),
        "installedBytes": os.path.getsize(path),
        "sha256": sha256(path + ".xz"),
        "installedSha256": sha256(path),
    }


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    source, out, exported = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(out, exist_ok=True)
    paths = {"food": os.path.join(out, "world.sqlite"), "ingredients": os.path.join(out, "ingredients.sqlite")}
    dbs = {
        "food": create(paths["food"], "CREATE TABLE food (code INTEGER PRIMARY KEY, name TEXT, brand TEXT, grams INTEGER, n BLOB, allergens INTEGER, traces INTEGER, additives BLOB)"),
        "ingredients": create(paths["ingredients"], "CREATE TABLE ingredients (code INTEGER PRIMARY KEY, text TEXT)"),
    }
    inserts = {
        "food": "INSERT OR IGNORE INTO food VALUES (?,?,?,?,?,?,?,?)",
        "ingredients": "INSERT OR IGNORE INTO ingredients VALUES (?,?)",
    }
    batches = {kind: [] for kind in dbs}
    additives = Additives()
    for kind, row in rows(source, additives):
        batch = batches[kind]
        batch.append(row)
        if len(batch) >= 50_000:
            dbs[kind].executemany(inserts[kind], batch)
            batch.clear()
    for kind, batch in batches.items():
        dbs[kind].executemany(inserts[kind], batch)

    food = dbs["food"]
    food.commit()
    count = food.execute("SELECT count(*) FROM food").fetchone()[0]
    if count < 1_000_000:
        sys.exit(f"only {count:,} products: the export looks wrong, nothing is published")
    food.execute("CREATE TABLE additive (id INTEGER PRIMARY KEY, code TEXT, name TEXT)")
    food.executemany("INSERT INTO additive VALUES (?,?,?)", additives.rows())

    order = ("allergens", ",".join(ALLERGENS))
    manifest = {"format": FORMAT, "exported": exported}
    manifest.update(finish(food, paths["food"], "food", exported, [order]))
    entry = {"name": "ingredients"}
    entry.update(finish(dbs["ingredients"], paths["ingredients"], "ingredients", exported))
    manifest["extras"] = [entry]

    with open(os.path.join(out, "manifest.json"), "w") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
