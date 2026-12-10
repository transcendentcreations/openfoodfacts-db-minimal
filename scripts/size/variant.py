"""Builds one variant of world.sqlite from the decoded stage with build.py's own block writer.

    python3 -I scripts/size/variant.py <stage.sqlite> <out.sqlite> <filters,comma> [--columnar] [--no-digit-tokens]
filters: sanity (build.checked on the decoded values), gtin (valid check digit), scanned (>= 1 scan),
macros_or_scanned (protein, carbohydrate and fat present, or scanned), brand_or_scanned (a brand, or scanned).
--columnar stores the nutrients one column per nutrient (needs a reader change: measurement only);
--no-digit-tokens leaves number-only words ("330", "0%", "500g") out of the name index.
"""
import os, sqlite3, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import build, verify

def values(blob):
    mask, pos, out = blob[0], 1, []
    for bit in range(8):
        if mask >> bit & 1:
            v, pos = verify.varint(blob, pos); out.append(v if bit == 0 else v / 10)
        else:
            out.append(None)
    return out

def keep(filters, code, n, scans, brand=None):
    if "scanned" in filters and scans < 1: return False
    if "macros_or_scanned" in filters and scans < 1 and (n[0] & 0b10110) != 0b10110: return False
    if "brand_or_scanned" in filters and scans < 1 and not brand: return False
    if "gtin" in filters and not build.valid_gtin(code): return False
    if "sanity" in filters:
        v = values(n); c = build.checked(list(v))
        if c is None: return False
        if c[0] != v[0]: return "repair"
    return True

def columnar_block(chunk):
    """encode_block, but section 4 is the masks then one varint column per nutrient."""
    first, raw = original(chunk)
    masks, cols = bytearray(), [bytearray() for _ in range(8)]
    for c in chunk:
        b = c[4]; masks.append(b[0]); pos = 1
        for bit in range(8):
            if b[0] >> bit & 1:
                start = pos; _, pos = verify.varint(b, pos); cols[bit] += b[start:pos]
    nutrients = bytes(masks) + b"".join(bytes(c) for c in cols)
    count, secs = verify.sections(raw)
    secs[3] = nutrients
    out = bytearray(build.varint(count))
    for s in secs: out += build.varint(len(s)) + bytes(s)
    return first, bytes(out)

if __name__ == "__main__":
    stage, path, filters = sys.argv[1], sys.argv[2], set(filter(None, sys.argv[3].split(",")))
    if "--no-digit-tokens" in sys.argv:
        import re
        base = build.index_text
        build.index_text = lambda b, n, sc: " ".join(w for w in base(b, n, sc).split() if not re.fullmatch(r"[\d.,%/x-]+[a-z]{0,2}", w.lower()))
    if "--columnar" in sys.argv:
        original = build.encode_block; build.encode_block = columnar_block
    work = path + ".stage"
    if os.path.exists(work): os.remove(work)
    src = sqlite3.connect(stage); dst = build.stage_database(work)
    batch, repaired = [], 0
    for row in src.execute("SELECT * FROM s ORDER BY code"):
        k = keep(filters, row[0], row[4], row[8], row[2])
        if not k: continue
        if k == "repair":
            v = build.checked(values(row[4])); row = row[:4] + (build.packed(v),) + row[5:]; repaired += 1
        batch.append(row)
        if len(batch) >= 100000: dst.executemany("INSERT INTO s VALUES (?,?,?,?,?,?,?,?,?)", batch); batch.clear()
    dst.executemany("INSERT INTO s VALUES (?,?,?,?,?,?,?,?,?)", batch); dst.commit()
    t = time.time()
    db, products, indexed = build.build_blocks(dst, path, build.BLOCK_SIZE, "all")
    db.execute("CREATE TABLE additive (id INTEGER PRIMARY KEY, code TEXT, name TEXT)")
    db.executemany("INSERT INTO additive VALUES (?,?,?)", src.execute("SELECT id, code, name FROM additive"))
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    db.executemany("INSERT INTO meta VALUES (?,?)", [("format", "3"), ("layout", "blocks"), ("blockSize", "1024"), ("nameIndex", "1"),
                   ("nameIndexScope", "all"), ("indexed", str(indexed)), ("products", str(products)), ("allergens", ",".join(build.ALLERGENS))])
    db.commit(); db.execute("VACUUM")
    blocks = db.execute("SELECT SUM(pgsize) FROM dbstat WHERE name='blocks'").fetchone()[0]
    fts = db.execute("SELECT SUM(pgsize) FROM dbstat WHERE name LIKE 'names%'").fetchone()[0]
    db.close(); dst.close(); os.remove(work)
    print(f"{os.path.basename(path)} filters={sorted(filters)} columnar={'--columnar' in sys.argv} products={products} repaired={repaired} "
          f"size={os.path.getsize(path)/1e6:.1f} MB blocks={blocks/1e6:.1f} names={fts/1e6:.1f} ({time.time()-t:.0f} s)")
