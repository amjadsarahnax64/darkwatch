"""Export the leaks (id, title, author, date, status, geo, category, summary, text sample) to CSV with personal data MASKED (D-094): e-mails, phones, cards, passwords, hashes. Raw text stays in the
database; `--raw` is the only way to export it unmasked and it prints a warning. Read-only.
  .venv/bin/python tools/export_leaks.py --db data/darkwatch.db --out leaks.csv [--raw]"""
import argparse
import csv
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import pii_mask  # noqa: E402

FIELDS = ("id", "external_id", "title", "actor", "published_at", "origin", "hidden_content_status", "reply_layer", "geo", "category", "severity", "summary", "text_sample")


def _cell(value):
    """CSV formula injection: a text cell that starts with = + - @ (or a tab / CR) would run as a formula in a spreadsheet; a leading ' makes it plain text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def rows(db_path):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(
            "SELECT l.id, l.external_id, l.title, l.actor, l.published_at, l.origin, l.hidden_content_status, l.reply_layer, "
            "a.geo_classification AS geo, a.category, a.severity_score AS severity, a.summary, substr(l.description, 1, 2000) AS text_sample FROM leaks l "
            "LEFT JOIN leak_analysis a ON a.id = (SELECT id FROM leak_analysis WHERE leak_id = l.id ORDER BY analyzed_at DESC, id DESC LIMIT 1) ORDER BY l.id")]
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--raw", action="store_true", help="do NOT mask (the file then holds real personal data)")
    args = ap.parse_args(argv)
    data = rows(args.db)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)          # created 0600, never briefly world-readable (audit L5)
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        for row in data:
            writer.writerow({k: _cell(row[k] if args.raw else pii_mask.mask(row[k])) for k in FIELDS})
    Path(args.out).chmod(0o600)
    print(f"exported {len(data)} leaks to {args.out} ({'RAW - contains real personal data' if args.raw else 'personal data masked'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
