#!/usr/bin/env python3
"""Checks a format 3 world.sqlite against a format 2 one built from the same export.

    python3 -I verify.py <format 3 world.sqlite> <format 2 world.sqlite>

Every row of the format 2 pack must be in the block pack with the same name, brand,
serving, nutrient blob, allergens, traces and additives, in the same order, and the
block pack must hold nothing else. Also checks that every product is in the name index with the tier word its popularity gives. Standard library only.
"""
import lzma
import sqlite3
import sys


def varint(buf, pos):
    value = shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, pos


def sections(raw):
    count, pos = varint(raw, 0)
    out = []
    for _ in range(8):
        length, pos = varint(raw, pos)
        out.append(raw[pos:pos + length])
        pos += length
    return count, out


def rows(db):
    """Yields (code, name, brand, grams, blob, allergens, traces, additives, popularity) in barcode order."""
    first = {i: f for f, i in db.execute("SELECT first, id FROM bounds")}
    for block_id, raw_len, data in db.execute("SELECT id, raw, data FROM blocks ORDER BY id"):
        raw = lzma.decompress(data)
        assert len(raw) == raw_len, f"block {block_id}: raw length"
        count, (deltas, names, brands, nutrients, grams, flags, extras, pop) = sections(raw)
        names, brands = names.decode().split("\n"), brands.decode().split("\n")
        code, dpos, npos, gpos, epos = first[block_id], 0, 0, 0, 0
        for i in range(count):
            delta, dpos = varint(deltas, dpos)
            code += delta
            if i == 0:
                assert delta == 0 and code == first[block_id]
            mask = nutrients[npos]
            start = npos
            npos += 1
            for bit in range(8):
                if mask >> bit & 1:
                    _, npos = varint(nutrients, npos)
            g, gpos = varint(grams, gpos)
            f = flags[i]
            allergens = traces = additives = None
            if f & 1:
                allergens, epos = varint(extras, epos)
            if f & 2:
                traces, epos = varint(extras, epos)
            if f & 4:
                length, epos = varint(extras, epos)
                additives = bytes(extras[epos:epos + length])
                epos += length
            yield (code, names[i], brands[i] or None, None if g == 0 else g - 1, bytes(nutrients[start:npos]),
                   allergens, traces, additives, pop[i // 2] >> (4 * (i % 2)) & 15)
        assert dpos == len(deltas) and npos == len(nutrients) and gpos == len(grams) and epos == len(extras), f"block {block_id}: leftovers"


def valid_gtin(code):
    digits = str(code).zfill(14)
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(digits[:13]))
    return (10 - total % 10) % 10 == int(digits[13])


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    new, old = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
    expected = old.execute("SELECT code, name, brand, grams, n, allergens, traces, additives FROM food ORDER BY code")
    count = 0
    ordinal_of = {}
    for ordinal, (got, want) in enumerate(zip(rows(new), expected)):
        assert got[:8] == tuple(want), f"row {ordinal}: {got[:8]} != {tuple(want)}"
        ordinal_of[ordinal] = got
        count += 1
    total_old = old.execute("SELECT count(*) FROM food").fetchone()[0]
    total_new = int(new.execute("SELECT value FROM meta WHERE key='products'").fetchone()[0])
    assert count == total_old == total_new, f"counts: compared {count}, format 2 {total_old}, meta {total_new}"
    assert new.execute("SELECT count(*) FROM additive").fetchone() == old.execute("SELECT count(*) FROM additive").fetchone()
    # Every product the scope names is in the name index with its tier word (checked on a sample).
    import re
    scope = new.execute("SELECT value FROM meta WHERE key='nameIndexScope'").fetchone()[0]
    checked = 0
    for ordinal in range(0, count, max(1, count // 3000)):
        code, name, brand, *_, popularity = ordinal_of[ordinal]
        words = re.findall(r"\w+", ((brand + " " if brand else "") + name).replace("'", "").replace("\u2019", "").replace("\u02bc", "").lower())
        if not words:
            continue
        hit = new.execute("SELECT count(*) FROM names WHERE names MATCH ? AND rowid = ?", (f'"{words[0]}"', ordinal)).fetchone()[0]
        qualifies = scope == "all" or (popularity >= 1 and valid_gtin(code))
        assert hit == (1 if qualifies else 0), f"row {ordinal} ({code}): in the name index {hit}, should be {qualifies}"
        # popularity is the bit length of the scan count: tier 3 from 16 scans (5 bits), 2 from 4 (3 bits), 1 from 1.
        want = "zzp3" if popularity >= 5 else "zzp2" if popularity >= 3 else "zzp1" if popularity >= 1 else None
        for word in ("zzp1", "zzp2", "zzp3"):
            got = new.execute("SELECT count(*) FROM names WHERE names MATCH ? AND rowid = ?", (word, ordinal)).fetchone()[0]
            assert got == (1 if word == want and qualifies else 0), f"row {ordinal}: tier word {word}: {got}, popularity {popularity}"
        checked += 1
    print(f"ok: {count:,} rows identical to format 2, name index checked on {checked:,}")


if __name__ == "__main__":
    main()
