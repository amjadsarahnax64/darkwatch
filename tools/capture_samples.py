"""Phase-6 sample capture: the ONLY code allowed to touch the real site in phase 6 (Owner decisions 12, 14).

Without --go it prints the plan and exits (no network). With --go it checks the preconditions, then
fetches at most MAX_PAGES pages through fetch_page in sample mode (host == SITE_REAL_BASE_URL,
GET + the single login POST, strict block detection: the FIRST 403/429/CAPTCHA/Cloudflare page stops
everything, no retry), and writes only SANITISED copies to tests/fixtures/real_html/.

Plan (max 5 pages): list page (anonymous) -> login page (unless the list redirected to it) ->
login POST (credentials from .env, never printed) -> list page (logged in) -> one thread page.
No reply, no images, no links, no downloads. Raw HTML goes to data/raw_html/ (gitignored, 600) and is
deleted by --purge-raw after the fixtures are verified.
"""
import argparse
import os
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums import auth, selectors  # noqa: E402
from core import block_detector, config, fetch, site_guard  # noqa: E402
from tools import sanitize_html  # noqa: E402

MAX_PAGES = 6
REQUIRED_TAGS = ("phase-3-done", "phase-5-done")
ROOT = config.ROOT
RAW_DIR = config.DATA_DIR / "raw_html"
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "real_html"
LIST_PATH_DEFAULT = "/Forum-Databases"
USER_ENV, CRED_ENV = auth.USER_ENV, auth.CRED_ENV


class CaptureStop(RuntimeError):
    """Capture stopped on purpose (unexpected page, precondition missing...). Nothing is retried."""


def plan(list_path=LIST_PATH_DEFAULT):
    return [
        ("1", "GET", f"<real base>{list_path}", "list page, anonymous (shows whether login is needed; may be the login page)"),
        ("2", "GET", "<login URL found on page 1>", "login page (skipped if page 1 already is the login page)"),
        ("3", "POST", "<login form action>", "the single login POST, credentials from .env"),
        ("4", "GET", f"<real base>{list_path}", "list page, logged in"),
        ("5", "GET", "<first thread link of page 4>", "thread page, NO reply"),
    ]


def check_preconditions(lock_file=None, data_dir=None, ws=None):
    """Raise CaptureStop unless tags, site lock and BLOCKED.flag state allow a real capture."""
    ws = Path(ws) if ws else ROOT.parent
    base = Path(data_dir) if data_dir else config.DATA_DIR
    if (base / site_guard.DONE_FLAG).exists() or (base / site_guard.GATE_FLAG).exists() or (base / site_guard.SESSION_GATE_FLAG).exists():
        # D-086: the phase-6 capture is a retired pre-gate path (no gate, no session counters). Once a pilot or a session exists it is refused: reads then go through the gates only.
        raise CaptureStop("the phase-6 sample capture is over (a pilot / session gate or PILOT_DONE.flag exists): real-site reads now go through the gates and their caps only")
    tags = subprocess.run(["git", "tag", "-l"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    missing = [t for t in REQUIRED_TAGS if t not in tags]
    if missing:
        raise CaptureStop(f"tags missing: {missing}")
    info = Path(lock_file) if lock_file else ws / ".site_lock" / "info"
    holder = next((ln.split("=", 1)[1].strip() for ln in info.read_text().splitlines() if ln.startswith("holder=")), "") if info.is_file() else ""
    if holder != "claude":
        raise CaptureStop("site lock not held by claude (bash ../scripts/site_lock.sh acquire claude)")
    flags = [p for p in ws.glob("build_*/data/BLOCKED.flag")] + [block_detector.flag_path(data_dir)]
    if any(p.exists() for p in flags):
        raise CaptureStop("a BLOCKED.flag exists")
    load_dotenv(ROOT / ".env")
    missing_env = [n for n in (USER_ENV, CRED_ENV, site_guard.REAL_URL_ENV) if not os.environ.get(n)]
    if missing_env:
        raise CaptureStop(f"env variables not set: {missing_env}")


def _find_login_form(html, page_url):
    """Read the login form from the REAL page (never guessed): returns (action_url, fields dict, names)."""
    soup = BeautifulSoup(html, "html.parser")
    for form in soup.find_all("form"):
        pw = form.find("input", {"type": "password"})
        if not pw:
            continue
        fields, user_field, remember = {}, None, None
        for inp in form.find_all("input"):
            name, kind = inp.get("name"), (inp.get("type") or "text").lower()
            if not name or kind in ("submit", "button", "image"):
                continue
            if kind == "hidden":
                fields[name] = inp.get("value", "")
            elif kind == "password":
                pass
            elif kind == "checkbox" and "remember" in name.lower():
                remember = name
            elif kind in ("text", "email") and user_field is None:
                user_field = name
            else:
                raise CaptureStop("unexpected extra field in the login form (stopping, ask the owner)")
        if not user_field:
            raise CaptureStop("login form without a username field")
        action = urljoin(page_url, form.get("action") or page_url)
        return action, fields, (user_field, pw.get("name"), remember)
    raise CaptureStop("no login form found on the page")


def _login_link(html, page_url):
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        if "login" in a["href"].lower():
            return urljoin(page_url, a["href"])
    return None


def _first_thread_link(html, page_url, thread_re=sanitize_html.THREAD_HREF):
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=thread_re):
        return urljoin(page_url, a["href"])
    return None


def _save_raw(name, html):
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.chmod(0o700)
    path = RAW_DIR / name
    path.write_text(html, encoding="utf-8")
    path.chmod(0o600)


RAW_ORDER = ("login_page.html", "list_page_anonymous.html", "list_page.html", "thread_before_reply.html",
             "thread_leak_unlock.html")
COUNT_FILE = config.DATA_DIR / "capture_request_count.txt"  # total real requests across capture runs (cap MAX_PAGES)


def _read_count(count_file=None):
    f = Path(count_file) if count_file else COUNT_FILE
    return int(f.read_text().strip()) if f.is_file() else 0


def _write_count(n, count_file=None):
    f = Path(count_file) if count_file else COUNT_FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(str(n))


def _leak_thread_link(list_html, page_url):
    """First regular list row that carries a thread prefix badge: structure-based, from the REAL list page."""
    soup = BeautifulSoup(list_html, "html.parser")
    for row in soup.select("tr.inline_row"):
        if row.select_one(".rf_tprefix"):
            link = row.select_one("span[id^=tid_] a[href]")
            if link:
                return urljoin(page_url, link["href"])
    return None


def sanitize_raw_dir(own_host, user, cred, fixture_dir=None):
    """(Re)build the sanitised fixtures from data/raw_html/ (no network). Returns {name: path}."""
    fixture_dir = Path(fixture_dir) if fixture_dir else FIXTURE_DIR
    fixture_dir.mkdir(parents=True, exist_ok=True)
    mapper, lines, saved = sanitize_html.NumberMapper(), [], {}
    for name in RAW_ORDER:
        raw = RAW_DIR / name
        if not raw.is_file():
            continue
        report = sanitize_html.SanitizeReport()
        clean = sanitize_html.sanitize(raw.read_text(encoding="utf-8"), username=user, own_host=own_host,
                                       mapper=mapper, report=report)
        if sanitize_html.leftover_secrets(clean, [user, cred]):
            raise CaptureStop(f"{name}: secrets left after sanitising, not saved")
        (fixture_dir / name).write_text(clean, encoding="utf-8")
        lines.extend(report.lines(name))
        saved[name] = str(fixture_dir / name)
    (fixture_dir / "SANITIZATION_REPORT.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return saved


def run(real_base_url, *, list_path=LIST_PATH_DEFAULT, data_dir=None, headless=True, notify=None,
        session_path=None, fixture_dir=None, strict=True, count_file=None):
    """Execute the capture. Returns {fixture name: path}. Raises CaptureStop / BlockedError / RealSiteRefused."""
    load_dotenv(ROOT / ".env")
    user, cred = os.environ[USER_ENV], os.environ[CRED_ENV]
    own_host = urlparse(real_base_url).hostname
    fixture_dir = Path(fixture_dir) if fixture_dir else FIXTURE_DIR
    session_path = session_path or auth.session_path()
    detector = block_detector.BlockDetector(status_streak_limit=0 if strict else block_detector.STATUS_STREAK_LIMIT)
    monitor = block_detector.BlockMonitor(data_dir=data_dir, notify=notify, detector=detector)
    sel = selectors.load()
    pages, saved = [0], {}

    def spend():
        """Check and persist the TOTAL request budget before every request (GET or the login POST)."""
        if _read_count(count_file) + 1 > MAX_PAGES:
            raise CaptureStop(f"total request cap {MAX_PAGES} reached ({_read_count(count_file)} used)")
        _write_count(_read_count(count_file) + 1, count_file)
        pages[0] += 1

    def get(session, url, logged_in=False, **kw):
        spend()
        return fetch.fetch_page(url, session=session, data_dir=data_dir, monitor=monitor, sample_mode=True,
                                logged_in=logged_in, **kw)

    def keep(name, result):
        _save_raw(name, result.html)
        saved[name] = str(fixture_dir / name)

    with fetch.BrowserSession(None, headless=headless) as session:
        list_url = real_base_url.rstrip("/") + list_path
        first = get(session, list_url)
        if block_detector._is_login(first.final_url):
            login_page, login_url = first, first.final_url
        else:
            keep("list_page_anonymous.html", first)
            login_url = _login_link(first.html, first.final_url)
            if not login_url:
                raise CaptureStop("no login link found on page 1 (stopping, ask the owner)")
            login_page = get(session, login_url)
        keep("login_page.html", login_page)
        action, hidden, (uf, pf, rf) = _find_login_form(login_page.html, login_page.final_url)
        form = dict(hidden)
        form.update({uf: user, pf: cred})
        if rf:
            form[rf] = "yes"
        spend()  # the single login POST
        post = fetch.fetch_page(action, method="POST", data=form, session=session, data_dir=data_dir, monitor=monitor,
                                sample_mode=True, allow_login_post=True)
        if any(t.lower() in post.html.lower() for t in sel["twofactor_text"]):
            raise CaptureStop("two-factor requested: use scripts/login_manual.py (ask the owner)")
        if any(t.lower() in post.html.lower() for t in sel["invalid_login_text"]):
            raise CaptureStop("credentials rejected: NOT retried")
        listing = get(session, list_url, logged_in=True)
        if block_detector._is_login(listing.final_url):
            raise CaptureStop("still on the login page after the login POST (stopping, ask the owner)")
        keep("list_page.html", listing)
        thread_url = _first_thread_link(listing.html, listing.final_url)
        if not thread_url:
            raise CaptureStop("no thread link found on the list page")
        keep("thread_before_reply.html", get(session, thread_url, logged_in=True))
        session.save_state(session_path)
    sanitize_raw_dir(own_host, user, cred, fixture_dir)
    return saved


def run_extra_thread(real_base_url, *, data_dir=None, headless=True, notify=None, session_path=None,
                     fixture_dir=None, count_file=None, list_raw=None):
    """ONE more GET (a regular leak thread picked from the saved raw list page) with the saved session.

    No reply, no link, no download. Strict block detection (first block signal stops, no retry).
    Counts against the total cap of MAX_PAGES real requests over all capture runs.
    """
    load_dotenv(ROOT / ".env")
    user, cred = os.environ[USER_ENV], os.environ[CRED_ENV]
    session_path = session_path or auth.session_path()
    if _read_count(count_file) + 1 > MAX_PAGES:
        raise CaptureStop(f"total request cap {MAX_PAGES} reached ({_read_count(count_file)} used)")
    raw_list = Path(list_raw) if list_raw else RAW_DIR / "list_page.html"
    if not raw_list.is_file() or not os.path.isfile(session_path):
        raise CaptureStop("saved raw list page or session missing")
    url = _leak_thread_link(raw_list.read_text(encoding="utf-8"), real_base_url.rstrip("/") + "/")
    if not url:
        raise CaptureStop("no regular leak thread row found on the saved list page")
    detector = block_detector.BlockDetector(status_streak_limit=0)
    monitor = block_detector.BlockMonitor(data_dir=data_dir, notify=notify, detector=detector)
    with fetch.BrowserSession(session_path, headless=headless) as session:
        _write_count(_read_count(count_file) + 1, count_file)  # counted before the request goes out
        result = fetch.fetch_page(url, session=session, data_dir=data_dir, monitor=monitor, sample_mode=True, logged_in=True)
    _save_raw("thread_leak_unlock.html", result.html)
    return sanitize_raw_dir(urlparse(real_base_url).hostname, user, cred, fixture_dir)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="really contact the real site (owner said go)")
    ap.add_argument("--list-path", default=LIST_PATH_DEFAULT)
    ap.add_argument("--extra-thread", action="store_true", help="with --go: fetch ONE more regular leak thread (request 6 of 6)")
    ap.add_argument("--resanitize", action="store_true", help="rebuild the sanitised fixtures from data/raw_html (no network)")
    ap.add_argument("--purge-raw", action="store_true", help="delete data/raw_html after the fixtures are verified")
    args = ap.parse_args()
    if args.purge_raw:
        for p in RAW_DIR.glob("*.html"):
            p.unlink()
        print("raw html purged")
        return 0
    if args.resanitize:
        load_dotenv(ROOT / ".env")
        saved = sanitize_raw_dir(urlparse(os.environ[site_guard.REAL_URL_ENV]).hostname, os.environ[USER_ENV], os.environ[CRED_ENV])
        print("re-sanitised:", ", ".join(sorted(saved)))
        return 0
    print("PLAN (max %d pages, 1 login POST, read-only):" % MAX_PAGES)
    for n, method, url, why in plan(args.list_path):
        print(f"  {n}. {method:4} {url}  - {why}")
    if not args.go:
        print("dry run: no network. Re-run with --go after the owner said go.")
        return 0
    try:
        check_preconditions()
        load_dotenv(ROOT / ".env")
        if args.extra_thread:
            saved = run_extra_thread(os.environ[site_guard.REAL_URL_ENV])
        else:
            saved = run(os.environ[site_guard.REAL_URL_ENV], list_path=args.list_path)
    except (CaptureStop, block_detector.BlockedError, site_guard.RealSiteRefused) as exc:
        print("STOPPED:", type(exc).__name__, str(exc)[:200])
        return 2
    for name, path in saved.items():
        print("saved", name, "->", os.path.relpath(path, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
