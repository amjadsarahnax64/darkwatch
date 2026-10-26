"""Re-send the critical Palestine pushes that ANALYSIS-ONLY mode deferred (D-109). Dry run by default; --apply sends them under the normal Discord policy (one compact message per leak, hourly /
daily caps, ids and numbers only). Refuses while BLOCKED.flag or a KILL_*.flag exists: clear the flag first. The alert rows and the urgent list were never missing; only the push was.
  .venv/bin/python tools/renotify_pending.py --db data/darkwatch.db            # list
  .venv/bin/python tools/renotify_pending.py --db data/darkwatch.db --apply"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import block_detector, db, palestine_notify  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    data_dir = Path(args.db).parent
    try:
        block_detector.guard_all_flags(data_dir)
    except block_detector.BlockedError as exc:
        print("REFUSED:", type(exc).__name__, "- clear BLOCKED.flag / the KILL flag first (this is the owner's step)")
        return 2
    conn = db.connect(args.db)
    try:
        rows = palestine_notify.renotify_pending(conn, data_dir=data_dir, apply=args.apply)
    finally:
        conn.close()
    for lid, result in rows:
        print(f"leak {lid}: {result}")
    print(f"{len(rows)} deferred push(es)" + ("" if args.apply else " (dry run: use --apply to send)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
