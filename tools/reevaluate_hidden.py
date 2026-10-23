"""Re-evaluate stored leaks whose text is only the site's hidden-content placeholder (D-077). No site contact, no model call, no .env.

  .venv/bin/python tools/reevaluate_hidden.py --db data/darkwatch.db            # DRY RUN (default): lists what it would do, writes nothing
  .venv/bin/python tools/reevaluate_hidden.py --db data/darkwatch.db --apply    # writes the 'hidden content only' analysis row + the reply decision of each such leak

Only a leak that has NO preliminary analysis yet is touched (idempotent: a second run finds nothing). A leak whose placeholder sits next to real text is left to the
normal analysis (the placeholder is stripped before the model sees the text); a leak a model already analysed is listed and never changed."""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db, hidden_placeholder, leak_analyzer, watchlist  # noqa: E402


def classify(conn):
    """[(leak_id, title, action)] with action in only_placeholder | placeholder_plus_content | already_analysed."""
    out = []
    for leak in conn.execute("SELECT id, title, description FROM leaks ORDER BY id"):
        if not hidden_placeholder.detect(leak["description"]):
            continue
        analysed = conn.execute("SELECT 1 FROM leak_analysis WHERE leak_id = ? AND pass_type = 'preliminary' LIMIT 1", (leak["id"],)).fetchone()
        if analysed:
            action = "already_analysed"
        elif hidden_placeholder.only_placeholder(leak["title"], leak["description"]):
            action = "only_placeholder"
        else:
            action = "placeholder_plus_content"
        out.append((leak["id"], leak["title"], action))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true", help="write (default is a dry run)")
    args = ap.parse_args(argv)
    if not Path(args.db).is_file():
        print("database not found:", args.db)
        return 2
    conn = db.connect(args.db) if args.apply else sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = classify(conn)
    for leak_id, title, action in rows:
        print(f"leak {leak_id}: {action}  ({(title or '')[:60]!r})")
    todo = [r for r in rows if r[2] == "only_placeholder"]
    if not rows:
        print("no leak carries the hidden-content placeholder")
    if not args.apply:
        print(f"DRY RUN: {len(todo)} leak(s) would get the 'hidden content only' analysis (no model call). Use --apply to write.")
        return 0
    entries = watchlist.load_entries(conn)
    for leak_id, _title, _action in todo:
        leak = conn.execute("SELECT * FROM leaks WHERE id = ?", (leak_id,)).fetchone()
        outcome = leak_analyzer.analyze_placeholder_only(conn, leak, entries)
        status = conn.execute("SELECT hidden_content_status FROM leaks WHERE id = ?", (leak_id,)).fetchone()[0]
        print(f"leak {leak_id}: analysed without a model -> geo {outcome.geo}, reply status {status}")
    print(f"APPLIED to {len(todo)} leak(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
