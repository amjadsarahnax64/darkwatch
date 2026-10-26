"""Manual start of the Backfill (read-only archive). Never started automatically (no cron/systemd).

Defaults to the local mock (config.SITE_BASE_URL); a real host is refused by the site guard unless the
pilot gate allows it. Prints counts only (no page text). Resume = run it again (checkpoint
`backfill_list_last_page`). Ctrl-C / SIGTERM stops cleanly after the current thread.

usage: .venv/bin/python tools/run_backfill.py --start [--max-pages N] [--base-url URL] [--list-path PATH]
"""
import argparse
import os
import signal
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums import auth  # noqa: E402
from adapters.darkforums.list_scraper import parse_list_page  # noqa: E402
from adapters.darkforums.thread_scraper import parse_thread_page  # noqa: E402
from core import page_checks, request_budget, backfill, backfill_eta, block_detector, config, db, dedup, fetch, rate_limiter, site_guard  # noqa: E402

LIST_PATH = "/Forum-Databases"


def make_sources(session, base_url, list_path, data_dir=None, monitor=None):
    """Production sources: GET only, through fetch_page (guard, limiter, block detector)."""
    def list_source(page_no):
        page = fetch.require_ok(fetch.fetch_page(f"{base_url.rstrip('/')}{list_path}?page={page_no}", session=session, data_dir=data_dir,
                                                 monitor=monitor, logged_in=True))
        return parse_list_page(page.html, page.final_url)

    def thread_source(row):
        page = fetch.require_ok(fetch.fetch_page(row.url, session=session, data_dir=data_dir, monitor=monitor, logged_in=True))
        data = parse_thread_page(page.html, page.final_url)
        page_checks.check_thread_page(page, data, data_dir=data_dir)     # D-109: an abnormal page is not stored; it stops stage 1 (evidence saved)
        return data
    return list_source, thread_source


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", action="store_true", help="required: the backfill is always started by hand")
    ap.add_argument("--max-pages", type=int)
    ap.add_argument("--base-url", default=config.SITE_BASE_URL)
    ap.add_argument("--list-path", default=LIST_PATH)
    ap.add_argument("--db", default=str(db.DB_PATH))
    ap.add_argument("--session-path")
    ap.add_argument("--data-dir", help="data directory holding BLOCKED.flag / KILL flags (default: data/)")
    args = ap.parse_args(argv)
    if not args.start:
        print("not started: pass --start (manual start only)")
        return 0
    if not site_guard.is_loopback_host(urlparse(args.base_url).hostname):
        print("REFUSED: the old backfill is FORBIDDEN on the real site until an abnormal-page breaker exists (D-110, owner decision 2026-10-26)")
        return 2
    try:
        block_detector.guard_startup(args.data_dir)
        site_guard.check_url_allowed(args.base_url + args.list_path, "GET", data_dir=args.data_dir)
    except (block_detector.BlockedError, site_guard.RealSiteRefused) as exc:
        print("REFUSED:", type(exc).__name__)
        return 2
    # scaled delays only against the local mock (tests); a real host always uses the full delays
    scale = float(os.environ.get("ACCEPT_DELAY_SCALE", "1.0")) if site_guard.is_loopback_host(urlparse(args.base_url).hostname) else 1.0
    args.data_dir = args.data_dir or str(Path(args.db).parent)  # limiter + budget files live next to the database
    rate_limiter.configure(args.data_dir, scale=scale)
    stop = {"flag": False}
    def on_signal(signum, _frame):
        if stop["flag"]:
            raise KeyboardInterrupt  # second signal: hard stop (a hung fetch can be interrupted)
        stop["flag"] = True
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, on_signal)
    session_path = args.session_path or auth.session_path()
    db.migrate_if_needed(args.db)  # older database: backup + add what is missing; new database: created
    conn = db.connect(args.db)
    site_id = dedup.ensure_site(conn, base_url=args.base_url)
    try:
        auth.ensure_session(session_path, base_url=args.base_url, data_dir=args.data_dir)
        with fetch.BrowserSession(session_path) as session:
            list_source, thread_source = make_sources(session, args.base_url, args.list_path, data_dir=args.data_dir)
            result = backfill.run_backfill(conn, site_id, list_source, thread_source, max_pages=args.max_pages,
                                           should_stop=lambda: stop["flag"])
    except (block_detector.BlockedError, site_guard.RealSiteRefused, auth.LoginNeedsManual, request_budget.BudgetExhausted) as exc:
        print("STOPPED:", type(exc).__name__)
        return 2
    print(f"backfill: pages={len(result.pages_visited)} last_page={result.last_page} total_pages={result.total_pages} "
          f"new={result.threads_new} duplicate={result.threads_duplicate} thread_errors={len(result.thread_errors)} "
          f"page_errors={len(result.page_errors)} stopped={result.stopped_reason}")
    print("eta:", backfill_eta.describe(backfill_eta.estimate(conn)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
