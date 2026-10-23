"""Re-check labels that were produced by a NON-primary model of the text chain (D-064) once the primary model is back.

  .venv/bin/python tools/requeue_degraded.py [--db FILE] [--data-dir DIR]            # DRY RUN (default): counts per model, nothing is sent, nothing written
  .venv/bin/python tools/requeue_degraded.py --apply [--limit N]                     # asks ONLY the primary model again, one leak at a time

Upgrade-only: a re-check can raise a label (or confirm it) but never lowers it; if the primary disagrees with a LOWER label the higher label is kept and the leak is
flagged for the owner. Three outages in a row stop the run (the primary is still down) and the labels stay degraded for the next try."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import block_detector, config, db, leak_analyzer  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(db.DB_PATH))
    ap.add_argument("--data-dir")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else Path(args.db).parent
    db.migrate_if_needed(args.db)
    conn = db.connect(args.db)
    rows = leak_analyzer.degraded_rows(conn)
    by_model = {}
    for r in rows:
        by_model[r["model_used"]] = by_model.get(r["model_used"], 0) + 1
    print(f"degraded labels: {len(rows)} {by_model}; primary: {config.llm_primary()}")
    if not args.apply:
        print("dry run: nothing sent, nothing written (use --apply once the primary model answers again)")
        return 0
    try:
        block_detector.guard_all_flags(data_dir)
        res = leak_analyzer.reanalyze_degraded(conn, limit=args.limit, data_dir=data_dir)
    except block_detector.BlockedError as exc:
        print("STOPPED:", type(exc).__name__)
        return 2
    print(f"re-checked: {res.analyzed}, unavailable: {len(res.unavailable)}, failed: {len(res.failed)}, stopped: {res.stopped_reason}")
    return 0 if res.stopped_reason == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
