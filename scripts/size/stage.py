"""Decodes a format 3 world.sqlite back into build.py's stage table `s` (and `additive`), and prints
field counts. The popularity nibble comes back as a scan count with the same bit length, so the
tier words are unchanged.

    python3 -I scripts/size/stage.py <world.sqlite> <stage.sqlite>
"""
import os
import sqlite3, sys, os, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import verify
src, dst = sys.argv[1], sys.argv[2]
if os.path.exists(dst): os.remove(dst)
db = sqlite3.connect(src); out = sqlite3.connect(dst)
out.execute("PRAGMA journal_mode=OFF"); out.execute("PRAGMA synchronous=OFF")
out.execute("CREATE TABLE s (code INTEGER PRIMARY KEY, name TEXT, brand TEXT, grams INTEGER, n BLOB, allergens INTEGER, traces INTEGER, additives BLOB, scans INTEGER)")
out.execute("CREATE TABLE additive (id INTEGER PRIMARY KEY, code TEXT, name TEXT)")
out.executemany("INSERT INTO additive VALUES (?,?,?)", db.execute("SELECT id, code, name FROM additive"))
st = collections.Counter(); batch = []
masks = collections.Counter()
for r in verify.rows(db):
    code, name, brand, grams, n, al, tr, ad, pop = r
    scans = (1 << (pop - 1)) if pop else 0   # same bit length, same tier word
    batch.append((code, name, brand, grams, n, al, tr, ad, scans))
    st["rows"] += 1; masks[n[0]] += 1
    if not n[0] & 1: st["no_energy"] += 1
    if n[0] == 1: st["energy_only"] += 1
    if n[0] & 1 and n[1] == 0 and n[0] == 1: st["energy_only_zero"] += 1
    if pop: st["scanned"] += 1
    if ad: st["with_additives"] += 1
    if al is not None: st["with_allergens"] += 1
    if tr is not None: st["with_traces"] += 1
    if grams is not None: st["with_grams"] += 1
    if brand: st["with_brand"] += 1
    if len(batch) >= 100000:
        out.executemany("INSERT INTO s VALUES (?,?,?,?,?,?,?,?,?)", batch); batch.clear()
out.executemany("INSERT INTO s VALUES (?,?,?,?,?,?,?,?,?)", batch); out.commit()
for k, v in sorted(st.items()): print(k, v)
print("masks (top)", masks.most_common(8))
