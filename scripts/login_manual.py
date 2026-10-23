"""Manual login fallback (visible browser): the owner logs in once, the session is saved.

Used only when the automatic login stops on CAPTCHA / 2FA / an unexpected page (Owner decision 14).
Default target is the local mock. A non-loopback host is refused by the real-site guard unless the
pilot gate is open. Credentials are typed by the owner in the browser; nothing is read or printed here.

usage: python scripts/login_manual.py [--base-url URL] [--session-path PATH] [--headless]
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums import auth, selectors  # noqa: E402
from core import block_detector, config, fetch, rate_limiter, site_guard  # noqa: E402


def _wait_for_owner(page):
    input("Log in in the browser window (tick Remember Me), then press Enter here to save the session... ")


def run(base_url=None, session_path=None, headless=False, on_ready=_wait_for_owner, data_dir=None):
    """Open the login page, let `on_ready(page)` complete the login, save storage_state. Returns the path."""
    base_url = base_url or config.SITE_BASE_URL
    session_path = session_path or auth.session_path()
    sel = selectors.load()
    login_url = base_url.rstrip("/") + sel["login_path"]
    site_guard.check_url_allowed(login_url, "GET", data_dir=data_dir)
    rate_limiter.wait_turn("read")
    with fetch.BrowserSession(None, headless=headless) as session:
        fetch.guard_session(session, data_dir=data_dir, allow_login_post=True)  # D-069: the owner's form POST is the login (D-068 made writes opt-in)
        page = session.context.new_page()
        page.goto(login_url)
        on_ready(page)
        monitor = block_detector.BlockMonitor(data_dir=data_dir)
        if sel["logged_in_marker"] not in page.content():
            rate_limiter.wait_turn("read")
            page.goto(base_url.rstrip("/") + sel["protected_path"])
        html = page.content()
        monitor.check({"status": 200, "url": login_url, "final_url": page.url, "html": html, "logged_in": False})
        if sel["logged_in_marker"] not in html:
            raise SystemExit("not logged in: session NOT saved")
        session.save_state(session_path)
        auth.reset_login_cap(data_dir)  # a manual login clears the global cap of 3
    if os.path.getsize(session_path) == 0:
        raise SystemExit("session file is empty")
    return session_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url")
    ap.add_argument("--session-path")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()
    print("session saved:", run(args.base_url, args.session_path, args.headless))
