#!/usr/bin/env python3
"""Builds the Yum barcode pack from the Open Food Facts CSV export.

    python3 -I build.py <products.csv.gz> <out dir> <export day, YYYY-MM-DD>

Writes into <out dir>:
    world.sqlite      what the app reads: one row per barcode
    world.sqlite.xz   what the app downloads
    manifest.json     the day, the count, the sizes and the SHA-256 of both files

Kept per product: barcode, name (80 characters at most), first brand, serving
in grams, and eight values per 100 g. A row needs a barcode of 8 to 14
digits, a name and an energy value.

Table `food`: code INTEGER PRIMARY KEY (the barcode as a number), name, brand,
grams INTEGER, n BLOB. The blob is one presence byte (bit 0 energy, 1 protein,
2 carbohydrate, 3 sugars, 4 fat, 5 saturated fat, 6 fibre, 7 salt) followed
by one varint per value present: energy in whole kcal, the rest in tenths of
a gram. Table `meta`: key, value.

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

FORMAT = 1
csv.field_size_limit(1 << 26)

# column in the export, upper bound per 100 g; the order is the blob's bit order
NUTRIENTS = [
    ("energy-kcal_100g", 900), ("proteins_100g", 100), ("carbohydrates_100g", 100), ("sugars_100g", 100),
    ("fat_100g", 100), ("saturated-fat_100g", 100), ("fiber_100g", 100), ("salt_100g", 100),
]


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


def rows(source):
    """Yields (code, name, brand, grams, blob) for every usable row of the export."""
    with gzip.open(source, "rt", encoding="utf-8", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(reader)
        index = {name: i for i, name in enumerate(header)}
        need = ["code", "product_name", "brands", "serving_quantity", "energy_100g"] + [c for c, _ in NUTRIENTS]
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
            values = [number(row[index[column]], limit) for column, limit in NUTRIENTS]
            if values[0] is None:
                kilojoules = number(row[index["energy_100g"]], 3800)
                if kilojoules is not None:
                    values[0] = round(kilojoules / 4.184)
            if values[0] is None:
                continue
            brand = row[index["brands"]].split(",")[0].strip()[:40] or None
            grams = number(row[index["serving_quantity"]], 5000)
            yield int(code), name, brand, None if grams is None else round(grams), packed(values)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    source, out, exported = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "world.sqlite")
    for stale in (path, path + ".xz"):
        if os.path.exists(stale):
            os.remove(stale)

    db = sqlite3.connect(path)
    db.execute("PRAGMA page_size=4096")
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.execute("CREATE TABLE food (code INTEGER PRIMARY KEY, name TEXT, brand TEXT, grams INTEGER, n BLOB)")
    batch = []
    for row in rows(source):
        batch.append(row)
        if len(batch) >= 50_000:
            db.executemany("INSERT OR IGNORE INTO food VALUES (?,?,?,?,?)", batch)
            batch.clear()
    db.executemany("INSERT OR IGNORE INTO food VALUES (?,?,?,?,?)", batch)
    db.commit()
    count = db.execute("SELECT count(*) FROM food").fetchone()[0]
    if count < 1_000_000:
        sys.exit(f"only {count:,} products: the export looks wrong, nothing is published")
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany("INSERT INTO meta VALUES (?,?)", [
        ("format", str(FORMAT)), ("source", "Open Food Facts"), ("exported", exported),
        ("licence", "Open Database License (ODbL) 1.0"), ("attribution", "© Open Food Facts contributors"),
        ("products", str(count)),
    ])
    db.commit()
    db.execute("VACUUM")
    db.close()

    with open(path, "rb") as plain, lzma.open(path + ".xz", "wb", preset=6) as compressed:
        for chunk in iter(lambda: plain.read(1 << 20), b""):
            compressed.write(chunk)

    manifest = {
        "format": FORMAT,
        "exported": exported,
        "products": count,
        "file": "world.sqlite.xz",
        "downloadBytes": os.path.getsize(path + ".xz"),
        "installedBytes": os.path.getsize(path),
        "sha256": sha256(path + ".xz"),
        "installedSha256": sha256(path),
    }
    with open(os.path.join(out, "manifest.json"), "w") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
