"""Take non-leak posts (category normalised to service_advertisement, D-094) OUT of the reply queue. DRY RUN by default; --apply writes. No site contact, no model call.
  .venv/bin/python tools/reevaluate_queue.py --db data/darkwatch.db            # lists the QUEUED leaks whose latest analysis is a non-leak category
  .venv/bin/python tools/reevaluate_queue.py --db data/darkwatch.db --apply    # sets them to skipped_low_interest / archive (only rows still `queued`)"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import categories, db  # noqa: E402


def candidates(conn):
    out = []
    for leak in conn.execute("SELECT id, external_id, title, reply_layer FROM leaks WHERE hidden_content_status = 'queued' ORDER BY id"):
        row = conn.execute("SELECT category FROM leak_analysis WHERE leak_id = ? AND pass_type = 'preliminary' ORDER BY analyzed_at DESC, id DESC LIMIT 1", (leak["id"],)).fetchone()
        if row is not None and categories.is_non_leak(row[0]):
            out.append((leak["id"], leak["external_id"], row[0], leak["reply_layer"]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if not Path(args.db).is_file():
        print("database not found:", args.db)
        return 2
    conn = db.connect(args.db) if args.apply else sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = candidates(conn)
    for lid, ext, cat, layer in rows:
        print(f"leak {lid} ({ext}): category {cat!r} is not a leak, queued in layer {layer} -> would be archived")
    if not args.apply:
        print(f"DRY RUN: {len(rows)} leak(s) would leave the reply queue. Use --apply to write.")
        return 0
    with conn:
        for lid, *_ in rows:
            conn.execute("UPDATE leaks SET hidden_content_status = 'skipped_low_interest', reply_layer = 'archive' WHERE id = ? AND hidden_content_status = 'queued'", (lid,))
    print(f"APPLIED: {len(rows)} leak(s) archived (not a data leak)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
