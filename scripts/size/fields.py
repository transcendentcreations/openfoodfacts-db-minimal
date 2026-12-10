"""Bytes per block section of a format 3 pack: raw, and each section compressed on its own.

    python3 -I scripts/size/fields.py <world.sqlite>
"""
import os
import sqlite3, sys, lzma, collections
from multiprocessing import Pool
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import verify
NAMES = ["barcodes", "names", "brands", "nutrients", "grams", "flags", "extras", "popularity"]
def one(args):
    raw_len, data = args
    raw = lzma.decompress(data)
    _, secs = verify.sections(raw)
    res = []
    for s in secs:
        res.append((len(s), len(lzma.compress(bytes(s), format=lzma.FORMAT_XZ, check=lzma.CHECK_NONE, preset=9 | lzma.PRESET_EXTREME))))
    return len(data), res
if __name__ == "__main__":
  db = sqlite3.connect(sys.argv[1])
  blocks = list(db.execute("SELECT raw, data FROM blocks"))
  raw = collections.Counter(); comp = collections.Counter(); total = 0
  with Pool(10) as p:
      for t, res in p.imap_unordered(one, blocks, chunksize=8):
          total += t
          for name, (r, c) in zip(NAMES, res): raw[name] += r; comp[name] += c
  print(f"blocks compressed together: {total/1e6:.1f} MB")
  for n in NAMES: print(f"{n:11s} raw {raw[n]/1e6:7.1f} MB  alone-compressed {comp[n]/1e6:6.1f} MB")
  