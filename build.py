#!/usr/bin/env python3
"""Builds the minimal Open Food Facts database from the CSV export.

    python3 -I build.py <products.csv.gz> <out dir> <export day, YYYY-MM-DD> [--format 3|2]

Writes into <out dir>:
    world          the main pack: what a barcode scan needs
    ingredients    the ingredient list as printed, per barcode (a SQLite file and its .xz)
and manifest.json: the day, the counts, the sizes and the SHA-256 of every file.

--format 3 (the default) writes world.sqlite as a block pack: one file that is
both the download and the installed file (see "world.sqlite, format 3" below).
--format 2 writes the older table pack, world.sqlite and its .xz (79 MB to
download, 208 MB on the phone). Both carry the same values for the same barcode.
--name-index all|scanned (format 3): the name index over every product (the default), or
only over products with a valid GTIN check digit and at least one scan (smaller).
Development flags: --block-size N (default 1024), --keep-stage, --reuse-stage.

world.sqlite, format 2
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

world.sqlite, format 3
    Every product of format 2 with every field kept, in blocks: the products
    sorted by barcode, `block size` (1,024) to a block, each block columnar and
    compressed on its own with LZMA (an .xz stream; Apple's Compression framework
    reads it as .lzma). A lookup reads one block of about 20 KB and scans it.

    blocks(id INTEGER PRIMARY KEY, raw INTEGER, data BLOB)
      id    the block's number; block b holds ordinals b*size ..< (b+1)*size
      raw   the length of the block once decompressed
      data  the compressed block
    bounds(first INTEGER PRIMARY KEY, id INTEGER)   the first barcode of each block
    additive(id, code, name) and meta(key, value) as in format 2, and in meta
      format 3, blockSize, nameIndex (1 when the next table exists), indexed
    names   FTS5, contentless (content=''), detail=none, columnsize=0,
            tokenize 'unicode61 remove_diacritics 2'; one column of "brand name"
            with apostrophes removed, plus a popularity tier word for a product
            that has been scanned on Open Food Facts: zzp1 (1 to 3 scans), zzp2
            (4 to 15), zzp3 (16 or more). Every product with a name is in it;
            rowid = the product's ordinal in barcode order (block = rowid / size,
            slot = rowid % size). There is no prefix index: query the last word as
            `word*`. A query fills its candidates from the most scanned tier down
            (`words AND zzp3`, then zzp2, zzp1, then `words NOT` any of them),
            because the hits come back in barcode order and bm25 is meaningless
            here. Rank by match quality, then popularity (the nibble in the block).

    A block, decompressed: a varint count, then eight sections, each a varint
    length and its bytes:
      1 barcodes     varints: the difference to the previous barcode (the first is
                     0; the block's first barcode is in `bounds`)
      2 names        UTF-8, one per row, separated by "\n"
      3 brands       the same; an empty one is "no brand"
      4 nutrients    each row's blob as in format 2, one after the other
      5 grams        a varint per row: 0 for none, else grams + 1
      6 flags        a byte per row: bit 0 allergens, 1 traces, 2 additives present
      7 extras       per row, in order, what its flags say: a varint allergens, a
                     varint traces, a varint length and the additives blob
      8 popularity   a nibble per row (row 2k in the low half of byte k):
                     min(15, bit length of unique_scans_n)

ingredients.sqlite
    ingredients(code INTEGER PRIMARY KEY, text): as on the pack, in the
    language it was entered in, 2,000 characters at most. Every product with
    a barcode and a name, with or without nutrition.

Open Food Facts is filled in by volunteers: a product with no allergen or
trace listed has not been declared free of it.

The export is untrusted input: fields are parsed defensively and nothing in
it is executed. Standard library only.
"""
import argparse
import csv
import gzip
import hashlib
import json
import lzma
import os
import sqlite3
import sys

FORMAT = 2
BLOCK_SIZE = 1024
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


def scan_count(text):
    try:
        return max(0, int(float(text)))
    except (TypeError, ValueError, OverflowError):
        return 0


def checked(values):
    """The values of one product, or None when they cannot be true.

    Volunteers type these in, and three mistakes are certain enough to act on
    (measured on the 2026-12-03 export, 3.36 million products with energy,
    protein, carbohydrate and fat):
      - kilojoules in the calorie field (the calories are 3.9 to 4.5 times
        what the macros add up to): about 10,000, divided by 4.184 here;
      - no calories at all beside 40 kcal or more of macros: about 6,500, dropped;
      - more than 105 g of protein, carbohydrate and fat in 100 g, more sugars
        than carbohydrate, more saturated fat than fat: about 7,000, dropped.
    Calories that merely differ from the macros stay: wine and beer are right
    (alcohol is not a macro here), and fibre and sweeteners explain others.
    """
    kcal, protein, carbs, sugars, fat, saturated = values[:6]
    if sugars is not None and carbs is not None and sugars > carbs + 0.5:
        return None
    if saturated is not None and fat is not None and saturated > fat + 0.5:
        return None
    if protein is None or carbs is None or fat is None:
        return values
    if protein + carbs + fat > 105:
        return None
    macros = 4 * protein + 4 * carbs + 9 * fat
    if kcal == 0 and macros >= 40:
        return None
    if macros > 20 and 3.9 <= kcal / macros <= 4.5:
        values = [round(kcal / 4.184)] + values[1:]
    return values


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

    kind "food": (code, name, brand, grams, blob, allergens, traces, additives, scans)
    kind "ingredients": (code, text)
    """
    with gzip.open(source, "rt", encoding="utf-8", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(reader)
        index = {name: i for i, name in enumerate(header)}
        need = ["code", "product_name", "brands", "serving_quantity", "energy_100g", "allergens", "traces_tags",
                "additives_tags", "additives_en", "ingredients_text", "unique_scans_n"] + [c for c, _ in NUTRIENTS]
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
            values = checked(values)
            if values is None:
                continue
            brand = row[index["brands"]].split(",")[0].strip()[:40] or None
            grams = number(row[index["serving_quantity"]], 5000)
            additives.learn(row[index["additives_en"]])
            yield "food", (
                code, name, brand, None if grams is None else round(grams), packed(values),
                allergen_mask(row[index["allergens"]]), allergen_mask(row[index["traces_tags"]]), additives.blob(row[index["additives_tags"]]),
                scan_count(row[index["unique_scans_n"]]),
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


def finish(db, path, table, exported, extra_meta=(), version=FORMAT):
    """Writes the meta table, compacts and compresses; returns the file's manifest entry."""
    db.commit()
    count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany("INSERT INTO meta VALUES (?,?)", [
        ("format", str(version)), ("source", "Open Food Facts"), ("exported", exported),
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


# MARK: Format 3, the block pack

def encode_block(chunk):
    """One block, uncompressed. chunk: rows (code, name, brand, grams, n, allergens, traces, additives, scans)."""
    first = chunk[0][0]
    deltas = b"".join(varint(c[0] - (chunk[i - 1][0] if i else first)) for i, c in enumerate(chunk))
    # The export has no line breaks inside a field; a stray one would shift every later name.
    names = "\n".join(c[1].replace("\n", " ") for c in chunk).encode()
    brands = "\n".join((c[2] or "").replace("\n", " ") for c in chunk).encode()
    nutrients = b"".join(c[4] for c in chunk)
    grams = b"".join(varint(0 if c[3] is None else c[3] + 1) for c in chunk)
    flags = bytes((c[5] is not None) | (c[6] is not None) << 1 | (c[7] is not None) << 2 for c in chunk)
    extras = bytearray()
    for c in chunk:
        if c[5] is not None:
            extras += varint(c[5])
        if c[6] is not None:
            extras += varint(c[6])
        if c[7] is not None:
            extras += varint(len(c[7])) + c[7]
    popularity = bytearray((len(chunk) + 1) // 2)
    for i, c in enumerate(chunk):
        popularity[i // 2] |= min(15, c[8].bit_length()) << (4 * (i % 2))
    out = bytearray(varint(len(chunk)))
    for section in (deltas, names, brands, nutrients, grams, flags, bytes(extras), bytes(popularity)):
        out += varint(len(section)) + section
    return first, bytes(out)


def valid_gtin(code):
    """The GTIN check digit of a barcode number (8 to 14 digits)."""
    digits = str(code).zfill(14)
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(digits[:13]))
    return (10 - total % 10) % 10 == int(digits[13])


def tier(scans):
    """The popularity tier word of a product, none when it was never scanned."""
    return "zzp3" if scans >= 16 else "zzp2" if scans >= 4 else "zzp1" if scans >= 1 else ""


def index_text(brand, name, scans):
    """What the name index holds for a product: "brand name", apostrophes removed
    so "Kellogg's" is the one word "kelloggs", and its popularity tier word."""
    text = f"{brand} {name}" if brand else name
    return (text.replace("'", "").replace("\u2019", "").replace("\u02bc", "") + " " + tier(scans)).strip()


def build_blocks(stage, path, block_size, name_index="all"):
    """Writes the block pack from the staged rows. Returns (products, indexed)."""
    for stale in (path, path + "-journal"):
        if os.path.exists(stale):
            os.remove(stale)
    db = sqlite3.connect(path)
    db.execute("PRAGMA page_size=4096")
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.execute("CREATE TABLE blocks (id INTEGER PRIMARY KEY, raw INTEGER, data BLOB)")
    db.execute("CREATE TABLE bounds (first INTEGER PRIMARY KEY, id INTEGER)")
    db.execute("CREATE VIRTUAL TABLE names USING fts5(t, tokenize='unicode61 remove_diacritics 2', "
               "content='', detail=none, columnsize=0)")
    query = "SELECT code, name, brand, grams, n, allergens, traces, additives, scans FROM s ORDER BY code"
    chunk, fts, products, indexed, block = [], [], 0, 0, 0

    def flush():
        nonlocal chunk, block
        first, raw = encode_block(chunk)
        data = lzma.compress(raw, format=lzma.FORMAT_XZ, check=lzma.CHECK_NONE, preset=9 | lzma.PRESET_EXTREME)
        db.execute("INSERT INTO blocks VALUES (?,?,?)", (block, len(raw), data))
        db.execute("INSERT INTO bounds VALUES (?,?)", (first, block))
        block += 1
        chunk = []

    for row in stage.execute(query):
        if name_index == "all" or (row[8] >= 1 and valid_gtin(row[0])):
            fts.append((products, index_text(row[2], row[1], row[8])))
            indexed += 1
            if len(fts) >= 100_000:
                db.executemany("INSERT INTO names(rowid, t) VALUES (?,?)", fts)
                fts.clear()
        chunk.append(row)
        products += 1
        if len(chunk) == block_size:
            flush()
    if chunk:
        flush()
    db.executemany("INSERT INTO names(rowid, t) VALUES (?,?)", fts)
    db.execute("INSERT INTO names(names) VALUES('optimize')")
    return db, products, indexed


def stage_database(path):
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.execute("CREATE TABLE s (code INTEGER PRIMARY KEY, name TEXT, brand TEXT, grams INTEGER, n BLOB, "
               "allergens INTEGER, traces INTEGER, additives BLOB, scans INTEGER)")
    return db


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0], usage="python3 -I build.py <products.csv.gz> <out dir> <export day> [--format 3|2]")
    parser.add_argument("source")
    parser.add_argument("out")
    parser.add_argument("exported")
    parser.add_argument("--format", type=int, choices=(2, 3), default=3)
    parser.add_argument("--block-size", type=int, default=BLOCK_SIZE)
    parser.add_argument("--name-index", choices=("all", "scanned"), default="all",
                        help="which products the name index holds: every one, or only those with a valid GTIN check digit and at least one scan")
    parser.add_argument("--min-products", type=int, default=1_000_000, help="refuse to publish fewer (tests lower it)")
    parser.add_argument("--keep-stage", action="store_true", help="development: keep out/stage.sqlite")
    parser.add_argument("--reuse-stage", action="store_true", help="development: skip reading the export; the ingredients file is not rebuilt")
    args = parser.parse_args()
    source, out, exported = args.source, args.out, args.exported
    os.makedirs(out, exist_ok=True)
    additives = Additives()
    ingredients_path = os.path.join(out, "ingredients.sqlite")
    ingredients = None if args.reuse_stage else create(ingredients_path, "CREATE TABLE ingredients (code INTEGER PRIMARY KEY, text TEXT)")

    if args.format == 2:
        world_path = os.path.join(out, "world.sqlite")
        food = create(world_path, "CREATE TABLE food (code INTEGER PRIMARY KEY, name TEXT, brand TEXT, grams INTEGER, n BLOB, allergens INTEGER, traces INTEGER, additives BLOB)")
        food_sql = "INSERT OR IGNORE INTO food VALUES (?,?,?,?,?,?,?,?)"
        trim = 8
    else:
        stage_path = os.path.join(out, "stage.sqlite")
        food = stage_database(stage_path) if not args.reuse_stage else sqlite3.connect(stage_path)
        food_sql = "INSERT OR IGNORE INTO s VALUES (?,?,?,?,?,?,?,?,?)"
        trim = 9
    insert = {"food": (food, food_sql, trim), "ingredients": (ingredients, "INSERT OR IGNORE INTO ingredients VALUES (?,?)", None)}
    batches = {"food": [], "ingredients": []}
    if not args.reuse_stage:
        for kind, row in rows(source, additives):
            batch = batches[kind]
            batch.append(row if kind == "ingredients" else row[:trim])
            if len(batch) >= 50_000:
                insert[kind][0].executemany(insert[kind][1], batch)
                batch.clear()
        for kind, batch in batches.items():
            insert[kind][0].executemany(insert[kind][1], batch)
        food.commit()
    table = "food" if args.format == 2 else "s"
    count = food.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    if count < args.min_products:
        sys.exit(f"only {count:,} products: the export looks wrong, nothing is published")

    order = ("allergens", ",".join(ALLERGENS))
    manifest = {"format": args.format, "exported": exported}
    if args.format == 2:
        food.execute("CREATE TABLE additive (id INTEGER PRIMARY KEY, code TEXT, name TEXT)")
        food.executemany("INSERT INTO additive VALUES (?,?,?)", additives.rows())
        manifest.update(finish(food, world_path, "food", exported, [order]))
    else:
        world_path = os.path.join(out, "world.sqlite")
        if not args.reuse_stage:
            food.execute("CREATE TABLE additive (id INTEGER PRIMARY KEY, code TEXT, name TEXT)")
            food.executemany("INSERT INTO additive VALUES (?,?,?)", additives.rows())
            food.commit()
        db, products, indexed = build_blocks(food, world_path, args.block_size, args.name_index)
        db.execute("CREATE TABLE additive (id INTEGER PRIMARY KEY, code TEXT, name TEXT)")
        db.executemany("INSERT INTO additive VALUES (?,?,?)", food.execute("SELECT id, code, name FROM additive"))
        meta = [
            ("format", "3"), ("layout", "blocks"), ("blockSize", str(args.block_size)), ("nameIndex", "1"), ("nameIndexScope", args.name_index),
            ("indexed", str(indexed)), ("source", "Open Food Facts"), ("exported", exported),
            ("licence", "Open Database License (ODbL) 1.0"), ("attribution", "© Open Food Facts contributors"),
            ("products", str(products)), order,
        ]
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        db.executemany("INSERT INTO meta VALUES (?,?)", meta)
        db.commit()
        db.execute("VACUUM")
        db.close()
        digest = sha256(world_path)
        size = os.path.getsize(world_path)
        # One file is the download and the installed pack: no .xz, nothing to unpack.
        manifest.update({
            "layout": "blocks", "nameIndex": True, "nameIndexScope": args.name_index, "blockSize": args.block_size, "products": products, "indexedProducts": indexed,
            "file": "world.sqlite", "downloadBytes": size, "installedBytes": size, "sha256": digest, "installedSha256": digest,
        })
        food.close()
        if not args.keep_stage and not args.reuse_stage:
            os.remove(os.path.join(out, "stage.sqlite"))
        stale = world_path + ".xz"
        if os.path.exists(stale):
            os.remove(stale)

    if ingredients is not None:
        entry = {"name": "ingredients"}
        entry.update(finish(ingredients, ingredients_path, "ingredients", exported))
        manifest["extras"] = [entry]

    with open(os.path.join(out, "manifest.json"), "w") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
