"""Bring an OLDER database up to the current schema (adds missing tables/columns/indexes/triggers, recreates the
urgent_leaks view). A consistent backup copy is written first (data/backups/<name>-premigration-<time>.db, mode 600).
Idempotent: running it on a current database does nothing. Never deletes or rewrites your data.

usage: .venv/bin/python tools/migrate_db.py [--db PATH] [--backup-dir DIR] [--check]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(db.DB_PATH))
    ap.add_argument("--backup-dir")
    ap.add_argument("--check", action="store_true", help="only list what is missing, change nothing")
    args = ap.parse_args(argv)
    path = Path(args.db)
    if not path.is_file():
        print(f"database not found: {path}")
        return 2
    gaps = db.schema_gaps(path)
    if args.check or not gaps:
        print("up to date" if not gaps else f"{len(gaps)} difference(s):")
        for g in gaps[:40]:
            print("  -", g)
        return 0 if not gaps else 1
    fixed = db.migrate_if_needed(path, args.backup_dir)
    print(f"migrated {path}: {len(fixed)} difference(s) fixed; backup in {Path(args.backup_dir) if args.backup_dir else path.parent / 'backups'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
