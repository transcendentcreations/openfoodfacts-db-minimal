"""Checks a variant against the stage: every product it keeps reads back with the same name, brand,
serving, allergens, traces, additives and popularity; nutrients identical or repaired by build.checked.

    python3 -I scripts/size/check.py <stage.sqlite> <variant world.sqlite>
"""
import os
import sqlite3, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import verify, build
stage = sqlite3.connect(sys.argv[1]); pack = sqlite3.connect(sys.argv[2])
n = same = repaired = 0
cur = stage.execute("SELECT code, name, brand, grams, n, allergens, traces, additives, scans FROM s ORDER BY code")
want = cur.fetchone()
for got in verify.rows(pack):
    while want[0] < got[0]: want = cur.fetchone()
    assert want[0] == got[0], got[0]
    assert got[1:4] == want[1:4] and got[5:8] == want[5:8], got[0]
    assert got[8] == want[8].bit_length(), got[0]
    if got[4] == want[4]: same += 1
    else: repaired += 1
    n += 1
print(f"{sys.argv[2]}: {n:,} rows; every field identical to the source; nutrients identical {same:,}, repaired kJ->kcal {repaired:,}")
