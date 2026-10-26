"""D-113: the site's OWN closed-board page ('This bulletin board is currently closed ... under Maintenance, we will be back soon', owner observation 2026-10-26) is a distinct classification:
not a block, not a failure of our code; the session stops safely at the FIRST detection (no BLOCKED.flag), evidence JSON written, the session check never calls it valid; a challenge or rate-limit
marker in the same page still makes it a block."""
import json
import random
import stat

import pytest
import requests

from adapters.darkforums import auth
from core import block_detector as bd
from core import db, fetch, live_monitor, rate_limiter, scheduler, site_guard
from tests.mock_forum.page_types import CLOSED_BOARD_MESSAGE, closed_board, themed
from tests.test_monitor import Clock


def observe(html, status=503, headers=None):
    return bd.BlockDetector().observe({"status": status, "url": "https://f/Forum-Databases?page=1", "final_url": "https://f/Forum-Databases?page=1", "html": html, "logged_in": True, "headers": headers or {}})


# ---------------------------------------------------------------- the old detector's verdict on the closed-board page (owner question 2) - pinned
def test_the_old_block_patterns_do_not_match_the_closed_board_page_so_it_was_never_a_block_by_pattern():
    for html in (closed_board(), "<html><head><title>DarkForums</title></head><body>" + CLOSED_BOARD_MESSAGE + "</body></html>",
                 "<html><head><title>DarkForums</title></head><body><h1>This bulletin board is currently closed</h1><p>Forums is under Maintenance, we will be back soon.</p></body></html>"):
        assert not bd._CHROME_TEXT.search(" ".join(bd._scan(html)[1]) + " " + bd._scan_detail(html)["all_text"])       # none of the 16 block / challenge wordings
        assert bd._scan(html)[2] is False and bd._scan(html)[0] is False                                              # no challenge markup, no captcha widget
        assert observe(html)["blocked"] is False


# ---------------------------------------------------------------- the classification
@pytest.mark.parametrize("status", [503, 200])
def test_a_closed_board_page_is_site_maintenance_not_a_block(status):
    r = observe(closed_board(), status)
    assert r["blocked"] is False and r["maintenance"]["kind"] == "site_maintenance" and r["maintenance"]["rule"].startswith("site_maintenance:")
    assert {"bulletin_board_closed", "currently_closed", "under_maintenance", "back_soon"} <= set(r["maintenance"]["markers"])
    ev = r["maintenance"]
    assert "t.me" not in json.dumps(ev) and "example_channel" not in ev["excerpt"] and len(ev["excerpt"]) <= 160 and "currently closed" in ev["excerpt"]
    assert ev["status"] == status and len(ev["sha256"]) == 64 and ev["path"] == "/Forum-Databases"


def test_each_single_marker_is_enough_on_a_page_without_posts():
    for text, name in (("This bulletin board is currently closed.", "bulletin_board_closed"), ("Site under maintenance", "under_maintenance"), ("We will be back soon", "back_soon"),
                       ("The shop is currently closed", "currently_closed")):
        r = observe(f"<html><head><title>x</title></head><body>{text}</body></html>")
        assert name in r["maintenance"]["markers"] and r["blocked"] is False


def test_a_challenge_or_rate_limit_marker_in_the_same_page_makes_it_a_block():
    for extra in ("<p>Checking your browser before accessing</p>", "<p>Too many requests</p>", "<script src='/cdn-cgi/challenge-platform/h/b/x'></script>", "<div class='h-captcha'></div>"):
        r = observe(closed_board(extra))
        assert r["blocked"] is True and "maintenance" not in r, extra
    assert observe(closed_board(), 503, {"cf-mitigated": "challenge"})["blocked"] is True
    assert observe(closed_board(), 503, {"x-ratelimit-remaining": "0"})["blocked"] is True


def test_the_same_words_in_a_forum_post_or_on_other_statuses_are_not_maintenance():
    post = "<html><head><title>T</title></head><body><div class='post classic'><div class='post_body'>The market is currently closed, under maintenance, we will be back soon.</div></div></body></html>"
    assert "maintenance" not in observe(post, 200) and observe(post, 200)["blocked"] is False
    assert "maintenance" not in observe(closed_board(), 404) and "maintenance" not in observe(closed_board(), 500)         # only the 200 / 503 answers of the owner's observation
    assert "maintenance" not in observe("<html><head><title>x</title></head><body>An ordinary page.</body></html>", 200)


def test_script_and_style_text_does_not_count():
    html = "<html><head><title>x</title><script>var s = 'currently closed under maintenance';</script><style>/* be back soon */</style></head><body>Welcome</body></html>"
    assert "maintenance" not in observe(html, 200)


def test_the_page_scan_stays_linear_on_hostile_markup():
    import time
    start = time.time()
    observe("<script " * 60000 + closed_board(), 503)
    assert time.time() - start < 5


# ---------------------------------------------------------------- the monitor: first detection stops safely
@pytest.fixture
def env(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    yield conn, tmp_path
    conn.close()


def run_cycles(env, outcomes):
    conn, tmp = env
    clock, alerts, it = Clock(), [], iter(outcomes)

    def cycle(guard):
        item = next(it)
        if isinstance(item, Exception):
            raise item
        return item
    mon = scheduler.Monitor(tmp, conn, cycle, clock=clock.time, sleep=clock.sleep, notify=alerts.append, rng=random.Random(5), interval=60, first_delay_max=0)
    return mon.run(max_cycles=len(outcomes)), alerts


def test_the_first_closed_board_page_stops_the_monitor_safely_no_flag_no_second_cycle(env):
    conn, tmp = env
    reason, alerts = run_cycles(env, [bd.SiteMaintenance("site under maintenance: under_maintenance"), {}, {}])
    assert reason.startswith("stopped: site under maintenance") and "not a block" in reason and not (tmp / "BLOCKED.flag").exists()
    row = conn.execute("SELECT alert_type, severity, message FROM alerts").fetchone()
    assert tuple(row[:2]) == ("script_stopped", "normal") and "site under maintenance" in row[2] and len(alerts) == 1


def test_a_thread_fetch_that_meets_the_closed_board_page_is_not_swallowed_as_an_item_error(env):
    from core import dedup
    conn, tmp = env
    site = dedup.ensure_site(conn)
    from adapters.darkforums.list_scraper import ListPage, ThreadRow
    rows = [ThreadRow(f"t-{i}", str(i), "u", "t") for i in range(300, 290, -1)]

    def thread_source(row):
        raise bd.SiteMaintenance("site under maintenance")
    with pytest.raises(bd.SiteMaintenance):
        live_monitor.run_cycle(conn, site, lambda n: ListPage(threads=rows), thread_source)
    assert conn.execute("SELECT status, error_log FROM scrape_runs").fetchone()[0] == "failed"


# ---------------------------------------------------------------- real Chromium: the whole path
@pytest.fixture
def chromium_site(site, mock, monkeypatch):
    monkeypatch.setattr(site_guard, "is_loopback_host", lambda host: False)
    monkeypatch.setattr(site_guard, "real_host", lambda: "127.0.0.1")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    monkeypatch.setenv("DARKWATCH_LEDGER_PHASE", "session:mt")
    site_guard.write_signed_flag(site, site_guard.SESSION_GATE_FLAG, {"session_id": "mt"})
    site_guard.activate_session("mt")
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "mode": "normal", "total_pages": 1}, timeout=5)
    rate_limiter.configure(site, scale=0.0, pilot_cap=60, cap_kind="session:mt")
    session_path = str(site / "s.json")
    auth.login(session_path, data_dir=site, notify=lambda m: None)
    yield site, mock, session_path
    rate_limiter.configure(None)
    requests.post(mock.base_url + "/__mock/control", json={"mode": "normal", "total_pages": 3}, timeout=5)


@pytest.mark.parametrize("mode", ["maintenance_503", "maintenance_200"])
def test_chromium_closed_board_page_raises_site_maintenance_writes_evidence_and_never_a_flag(chromium_site, mode):
    site, mock, session_path = chromium_site
    requests.post(mock.base_url + "/__mock/control", json={"mode": mode}, timeout=5)
    monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    with pytest.raises(bd.SiteMaintenance):
        fetch.fetch_page(mock.base_url + "/Forum-Databases?page=1&token=SECRETQUERY", session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)
    assert not (site / "BLOCKED.flag").exists()
    files = sorted((site / "block_evidence").glob("*maintenance*.json"))
    assert len(files) == 1 and stat.S_IMODE(files[0].stat().st_mode) == 0o600
    ev = json.loads(files[0].read_text())
    assert ev["kind"] == "site_maintenance" and ev["status"] == (503 if mode == "maintenance_503" else 200) and "SECRETQUERY" not in files[0].read_text() and "t.me" not in files[0].read_text()
    assert ev["ledger_id"] and ev["headers"].get("server") and ev["path"] == "/Forum-Databases"
    log = requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]
    assert not [p for m, p in log if "t.me" in p or "example_channel" in p]                      # the page's own link was never used


def test_chromium_the_session_check_does_not_call_a_closed_board_page_valid(chromium_site):
    site, mock, session_path = chromium_site
    requests.post(mock.base_url + "/__mock/control", json={"mode": "maintenance_200"}, timeout=5)
    monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    with pytest.raises(bd.SiteMaintenance):
        auth.check_session(session_path, base_url=mock.base_url, data_dir=site, monitor=monitor)


def test_chromium_a_closed_board_page_with_a_challenge_marker_is_a_block(chromium_site):
    site, mock, session_path = chromium_site
    requests.post(mock.base_url + "/__mock/control", json={"mode": "maintenance_challenge"}, timeout=5)
    monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    with pytest.raises(bd.BlockedError):
        fetch.fetch_page(mock.base_url + "/Forum-Databases?page=1", session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)
    assert (site / "BLOCKED.flag").exists()


# ---------------------------------------------------------------- the failed session check leaves a row, the summary says it
def test_a_maintenance_stop_at_the_session_check_leaves_a_run_row_and_the_summary_says_maintenance(env):
    import time
    from core import dedup
    from core.monitor_cycle import make_cycle
    from tools import run_session
    conn, tmp = env
    site = dedup.ensure_site(conn)

    def check():
        raise bd.SiteMaintenance("site under maintenance: under_maintenance")
    list_source = lambda n: None             # noqa: E731
    with pytest.raises(bd.SiteMaintenance):
        make_cycle(conn, site, list_source, list_source, data_dir=tmp, ensure_session=check)(lambda: None)
    since = time.time() - 3600
    n = run_session._db_numbers(str(tmp / "m.db"), "s1", since)
    assert n["maintenance"] == 1 and n["cycles_failed"] == 0 and n["lists_read"] == 0
    args = type("A", (), {"minutes": 60, "leaks": 5, "reads": 40, "pages": 1, "watch": False, "db": str(tmp / "m.db")})()
    text = run_session.summary(args, tmp, "s1", since, "stopped: site under maintenance (the site's own closed-board page; not a block, BLOCKED.flag was not written)", 0)[0]
    assert "الموقع تحت الصيانة (site under maintenance)" in text and "no list was read" in text and "أشياء غير عادية: ما في" not in text
    assert run_session.is_clean_end(0, "stopped: site under maintenance (...)", n) is False


# ---------------------------------------------------------------- D-113 audit follow-ups (M1, M2, L5)
def test_audit_m1_a_login_page_with_maintenance_words_still_reports_the_expired_session():
    html = "<html><head><title>Login</title></head><body><form action='member.php'><input name='password'></form><footer>Parts of the forum are under maintenance, back soon.</footer></body></html>"
    r = bd.BlockDetector().observe({"status": 200, "url": "https://f/Forum-Databases", "final_url": "https://f/member.php?action=login", "html": html, "logged_in": True, "headers": {}})
    assert r["blocked"] is True and r["reason"] == "unexpected_login_redirect_with_valid_session" and "maintenance" not in r


def test_audit_m2_login_does_not_count_site_maintenance_as_a_failed_attempt(site, tmp_path, monkeypatch):
    monkeypatch.setenv("SITE_PASSWORD", "x")

    def boom(*a, **k):
        raise bd.SiteMaintenance("site under maintenance: test")
    monkeypatch.setattr(fetch, "fetch_page", boom)
    with pytest.raises(bd.SiteMaintenance):
        auth.login(str(tmp_path / "s.json"), data_dir=site, notify=lambda m: None)
    assert auth.login_failures(site) == 0


def test_audit_l5_the_excerpt_masks_links_handles_and_the_phrase_before_a_forum_marker_is_found():
    html = ("<html><head><title>DarkForums</title></head><body><h1>This bulletin board is currently closed</h1>"
            "<p>Updates: https://t.me/example_channel @example_handle www.example.org mail me a@b.co</p></body></html>")
    r = observe(html, 503)
    ex = r["maintenance"]["excerpt"]
    assert "t.me" not in ex and "example_handle" not in ex and "www." not in ex and "[link]" in ex or "currently closed" in ex
    assert "t.me" not in json.dumps(r["maintenance"]) and "example_handle" not in json.dumps(r["maintenance"])
