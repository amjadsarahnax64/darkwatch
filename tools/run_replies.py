"""Manual start of the reply queue (unlock hidden content with one neutral reply per queued thread).

On the local mock (default) the mock's hidden-content structure is used. For a REAL host the structure comes from
config/darkforums_selectors.yaml, which is EMPTY today, so every real-host reply is refused (fail closed, D-027); in
addition the pilot gate, the auto-reply switch and the owner's approval of the wordings are required.
Prints counts only. Stops at the pacing caps (decision 18); a block stops everything.

usage: .venv/bin/python tools/run_replies.py --start [--db PATH] [--base-url URL] [--max-replies N] [--session-path PATH]
"""
import argparse
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums import auth, reply, selectors  # noqa: E402
from core import request_budget, block_detector, config, db, fetch, rate_limiter, site_guard  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--db", default=str(db.DB_PATH))
    ap.add_argument("--base-url", default=config.SITE_BASE_URL)
    ap.add_argument("--max-replies", type=int)
    ap.add_argument("--session-path")
    ap.add_argument("--data-dir")
    args = ap.parse_args(argv)
    if not args.start:
        print("not started: pass --start (manual start only)")
        return 0
    loopback = site_guard.is_loopback_host(urlparse(args.base_url).hostname)
    try:
        block_detector.guard_startup(args.data_dir)
        site_guard.check_url_allowed(args.base_url + "/", "GET", data_dir=args.data_dir)
    except (block_detector.BlockedError, site_guard.RealSiteRefused) as exc:
        print("REFUSED:", type(exc).__name__)
        return 2
    data_dir = args.data_dir or str(Path(args.db).parent)  # limiter + budget files live next to the database
    rate_limiter.configure(data_dir, scale=float(os.environ.get("ACCEPT_DELAY_SCALE", "1.0")) if loopback else 1.0)
    sel = {**selectors.load(), **(selectors.MOCK_REPLY_STRUCTURE if loopback else {})}  # send_reply picks by the LEAK's host anyway
    db.migrate_if_needed(args.db)
    conn = db.connect(args.db)
    session_path = args.session_path or auth.session_path()
    try:
        auth.ensure_session(session_path, base_url=args.base_url, data_dir=args.data_dir)
        with fetch.BrowserSession(session_path) as session:
            summary = reply.run_reply_queue(conn, reply.HttpReplySender(session, sel=sel, data_dir=args.data_dir), sel=sel,
                                            data_dir=args.data_dir, max_replies=args.max_replies)
    except (block_detector.BlockedError, site_guard.RealSiteRefused, auth.LoginNeedsManual, request_budget.BudgetExhausted) as exc:
        print("STOPPED:", type(exc).__name__)
        return 2
    print("replies:", ", ".join(f"{k}={v}" for k, v in summary.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
