"""PRINT how the stored `leak_analysis.category` values would be normalised (D-092 proposal). READ-ONLY: the database is opened read-only; there is no --apply.
  .venv/bin/python tools/normalize_categories.py --db data/darkwatch.db"""
import argparse
import collections
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import categories  # noqa: E402


def mapping(db_path):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT category, COUNT(*) FROM leak_analysis GROUP BY category ORDER BY 2 DESC, 1").fetchall()
    finally:
        conn.close()
    return [(raw, n, categories.normalize(raw)) for raw, n in rows]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    args = ap.parse_args(argv)
    rows = mapping(args.db)
    print(f"{'stored value':32} {'n':>3}  ->  normalised")
    for raw, n, new in rows:
        print(f"{str(raw)!r:32} {n:>3}  ->  {new}" + ("" if str(raw) == new else "   (changes)"))
    after = collections.Counter()
    for _raw, n, new in rows:
        after[new] += n
    print(f"\ndistinct before: {len(rows)}  after: {len(after)}  {dict(after)}")
    print("DRY RUN ONLY: nothing was written; the allowed list is core/categories.CATEGORIES")
    return 0


if __name__ == "__main__":
    sys.exit(main())
