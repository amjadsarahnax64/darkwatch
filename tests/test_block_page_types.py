"""D-107: the block detector against the page types a thread URL can answer with (tests/mock_forum/page_types.py). EXPECTED is the verdict table recorded BEFORE any change of the detector
(2026-10-26); the tests pin it, so a later edit that loosens (or tightens) a pattern shows up here. The evidence record is checked for every page that blocks."""
import json
import os
import stat

import pytest
import requests

from core import block_detector as bd
from core import db
from tests.mock_forum.page_types import PAGES

CHROME_PATTERN = 'verify\\s+(that\\s+)?you\\s+are\\s+(a\\s+)?human|are\\s+you\\s+a\\s+robot|أثبت\\s+(إنك|أنك|انك)\\s+(إنسان|انسان)|just\\s+a\\s+moment|checking\\s+your\\s+browser|ddos-guard|attention\\s+required|error\\s+1020|access\\s+denied\\s*[-:|]?\\s*cloudflare|too\\s+many\\s+requests|rate\\s+limit(ed|\\s+exceeded)|you\\s+(have\\s+been|are)\\s+(blocked|banned)|your\\s+(account|ip(\\s+address)?)\\s+(has\\s+been|was)\\s+(suspended|banned|blocked|disabled)|access\\s+has\\s+been\\s+(blocked|restricted)|تم\\s+حظر(ك|\\s+حسابك)|تم\\s+تعليق\\s+حسابك'
EXPECTED = {'normal_thread_talking_about_captchas': (False, None), 'permission_denied_themed': (False, None), 'permission_denied_bare': (False, None), 'removed_thread_themed': (False, None), 'removed_thread_bare': (False, None), 'awaiting_moderation_themed': (False, None), 'maintenance_bare': (False, None), 'maintenance_bare_503': (False, None), 'cdn_bad_gateway_502': (False, None), 'cdn_error_520_text': (False, None), 'rate_limit_text_bare': (True, 'challenge_or_block_page'), 'rate_limit_text_themed_short': (True, 'challenge_or_block_page'), 'access_restricted_text_bare': (True, 'challenge_or_block_page'), 'account_banned_text_themed': (True, 'challenge_or_block_page'), 'empty_200': (False, None), 'html_skeleton_only': (False, None), 'challenge_cloudflare_markup': (True, 'challenge_or_block_page'), 'challenge_ddosguard': (True, 'challenge_or_block_page'), 'challenge_captcha_widget': (True, 'captcha_or_human_check'), 'challenge_verify_human_h1_long': (True, 'challenge_or_block_page')}
EXPECTED.update({"thread_post_without_title": (False, None), "thread_with_assets": (False, None)})       # added with D-109 (normal pages for the abnormal-page rule)
RULE_PREFIX = {"rate_limit_text_bare": "chrome_text:too_many_requests", "rate_limit_text_themed_short": "chrome_text:rate_limit", "access_restricted_text_bare": "chrome_text:access_blocked",
               "account_banned_text_themed": "chrome_text:account_suspended", "challenge_cloudflare_markup": "markup:/cdn-cgi/challenge-platform", "challenge_ddosguard": "markup:ddos-guard.net",
               "challenge_captcha_widget": "captcha:widget_class", "challenge_verify_human_h1_long": "chrome_text:verify_human"}


def observe(name):
    html, status = PAGES[name]
    return bd.BlockDetector().observe({"status": status, "url": "https://forum.example/Thread-1?x=1", "final_url": "https://forum.example/Thread-1?x=1", "html": html, "logged_in": True})


def test_no_pattern_of_the_detector_was_changed():
    assert bd._CHROME_TEXT.pattern == CHROME_PATTERN
    assert bd._CHROME_TEXT.pattern == "|".join(p for _, p in bd._CHROME_ALTS)
    assert bd._CHALLENGE_MARKUP == ("cf-browser-verification", "cf-chl-", "/cdn-cgi/challenge-platform", "ddos-guard.net")


@pytest.mark.parametrize("name", sorted(PAGES))
def test_verdict_of_every_page_type_is_the_recorded_one(name):
    r = observe(name)
    assert (r["blocked"], r["reason"]) == tuple(EXPECTED[name])


@pytest.mark.parametrize("name", sorted(n for n in PAGES if EXPECTED[n][0]))
def test_every_block_comes_with_an_evidence_record(name):
    ev = observe(name)["evidence"]
    html = PAGES[name][0]
    assert ev["rule"] == RULE_PREFIX[name] and ev["part"] and ev["page_chars"] == len(html) and len(ev["sha256"]) == 64
    assert len(ev["excerpt"]) <= 160 and ev["excerpt"].isprintable() and ev["path"] == "/Thread-1" and "x=1" not in json.dumps(ev)       # path without the query
    assert "forum_markers" in ev and ev["status"] == PAGES[name][1]


def test_a_normal_thread_page_about_captchas_is_not_judged_by_its_text():
    assert observe("normal_thread_talking_about_captchas")["blocked"] is False


def test_removed_permission_maintenance_and_cdn_error_pages_do_not_trip_the_detector():
    for name in ("removed_thread_themed", "removed_thread_bare", "permission_denied_themed", "permission_denied_bare", "awaiting_moderation_themed", "maintenance_bare",
                 "maintenance_bare_503", "cdn_bad_gateway_502", "cdn_error_520_text", "empty_200", "html_skeleton_only"):
        assert observe(name)["blocked"] is False, name


# ---------------------------------------------------------------- the effects of a block: flag 0600 with the rule, evidence file, alert row
def test_a_block_writes_a_0600_flag_with_the_rule_an_evidence_file_and_an_alert_row(tmp_path, monkeypatch):
    monkeypatch.delenv(bd.SAVE_HTML_ENV, raising=False)
    path = tmp_path / "e.db"
    db.init_db(path)
    html, status = PAGES["rate_limit_text_bare"]
    monitor = bd.BlockMonitor(data_dir=tmp_path, db_path=str(path), notify=lambda m: None)
    with pytest.raises(bd.BlockedError):
        monitor.check({"status": status, "url": "https://forum.example/Thread-9", "final_url": "https://forum.example/Thread-9", "html": html, "logged_in": True,
                       "ledger_id": "abc123def456", "subresources": 0})
    flag = tmp_path / "BLOCKED.flag"
    assert stat.S_IMODE(flag.stat().st_mode) == 0o600
    text = flag.read_text()
    assert "reason=challenge_or_block_page" in text and "rule=chrome_text:too_many_requests" in text
    name = [l.split("=", 1)[1] for l in text.splitlines() if l.startswith("evidence=")][0]
    ev_dir = tmp_path / bd.EVIDENCE_DIR
    assert stat.S_IMODE(ev_dir.stat().st_mode) == 0o700 and stat.S_IMODE((ev_dir / name).stat().st_mode) == 0o600
    record = json.loads((ev_dir / name).read_text())
    assert record["rule"] == "chrome_text:too_many_requests" and record["part"] == "visible_text" and record["ledger_id"] == "abc123def456" and record["subresources"] == 0
    assert record["full_html_saved"] is False and not list(ev_dir.glob("*.html")) and html not in json.dumps(record)       # never the page by default
    import sqlite3
    row = sqlite3.connect(path).execute("SELECT alert_type, severity, message FROM alerts").fetchone()
    assert row[0] == "system_block" and row[1] == "critical" and "chrome_text:too_many_requests" in row[2] and name in row[2]


def test_the_page_itself_is_kept_only_with_the_explicit_owner_switch(tmp_path, monkeypatch):
    monkeypatch.setenv(bd.SAVE_HTML_ENV, "1")
    html, status = PAGES["access_restricted_text_bare"]
    monitor = bd.BlockMonitor(data_dir=tmp_path, notify=lambda m: None)
    with pytest.raises(bd.BlockedError):
        monitor.check({"status": status, "url": "https://forum.example/Thread-9", "final_url": "https://forum.example/Thread-9", "html": html, "logged_in": True})
    [page] = list((tmp_path / bd.EVIDENCE_DIR).glob("*.html"))
    assert stat.S_IMODE(page.stat().st_mode) == 0o600 and page.read_text() == html
    assert json.loads(next((tmp_path / bd.EVIDENCE_DIR).glob("*.json")).read_text())["full_html_saved"] is True


def test_an_unwritable_evidence_directory_never_hides_the_block(tmp_path, monkeypatch):
    (tmp_path / bd.EVIDENCE_DIR).write_text("a FILE where the directory should be")
    html, status = PAGES["rate_limit_text_bare"]
    monitor = bd.BlockMonitor(data_dir=tmp_path, notify=lambda m: None)
    with pytest.raises(bd.BlockedError):
        monitor.check({"status": status, "url": "https://forum.example/Thread-9", "final_url": "https://forum.example/Thread-9", "html": html, "logged_in": True})
    assert (tmp_path / "BLOCKED.flag").exists() and "evidence=" not in (tmp_path / "BLOCKED.flag").read_text()


# ---------------------------------------------------------------- real Chromium against the mock: the whole path, ledger id and sub-resource count included
@pytest.fixture
def chromium_pages(site, mock, monkeypatch):
    from core import rate_limiter, site_guard
    monkeypatch.setattr(site_guard, "is_loopback_host", lambda host: False)
    monkeypatch.setattr(site_guard, "real_host", lambda: "127.0.0.1")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    monkeypatch.setenv("DARKWATCH_LEDGER_PHASE", "session:pt")
    site_guard.write_signed_flag(site, site_guard.SESSION_GATE_FLAG, {"session_id": "pt"})
    site_guard.activate_session("pt")
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "thread_page_type": "", "total_pages": 1}, timeout=5)
    rate_limiter.configure(site, scale=0.0, pilot_cap=60, cap_kind="session:pt")
    yield site, mock
    rate_limiter.configure(None)
    requests.post(mock.base_url + "/__mock/control", json={"thread_page_type": "", "mode": "normal", "total_pages": 3}, timeout=5)


@pytest.mark.parametrize("name", ["removed_thread_themed", "permission_denied_bare", "maintenance_bare", "rate_limit_text_bare", "challenge_cloudflare_markup", "access_restricted_text_bare"])
def test_chromium_path_verdict_and_evidence_for_page_types(chromium_pages, name):
    from adapters.darkforums import auth
    from core import fetch
    site, mock = chromium_pages
    session_path = str(site / "s.json")
    auth.login(session_path, data_dir=site, notify=lambda m: None)
    requests.post(mock.base_url + "/__mock/control", json={"thread_page_type": name}, timeout=5)
    monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    url = mock.base_url + "/Thread-Synthetic-3"
    if not EXPECTED[name][0]:
        result = fetch.fetch_page(url, session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)
        assert result.status == PAGES[name][1] and not (site / "BLOCKED.flag").exists()
        return
    with pytest.raises(bd.BlockedError):
        fetch.fetch_page(url, session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)
    text = (site / "BLOCKED.flag").read_text()
    assert f"rule={RULE_PREFIX[name]}" in text
    record = json.loads(next((site / bd.EVIDENCE_DIR).glob("*.json")).read_text())
    assert record["ledger_id"] and isinstance(record["subresources"], int) and record["path"] == "/Thread-Synthetic-3"


# ---------------------------------------------------------------- audit D-107: evidence can never hide a block
def _block_obs(url, html):
    return {"status": 200, "url": url, "final_url": url, "html": html, "logged_in": True}


def test_a_lone_surrogate_in_the_url_cannot_skip_the_flag(tmp_path):
    html, _ = PAGES["rate_limit_text_bare"]
    with pytest.raises(bd.BlockedError):
        bd.BlockMonitor(data_dir=tmp_path, notify=lambda m: None).check(_block_obs("https://forum.example/Thread-\ud800", html))
    assert (tmp_path / "BLOCKED.flag").exists()


def test_a_malformed_final_url_still_blocks_and_writes_the_flag(tmp_path):
    html, _ = PAGES["rate_limit_text_bare"]
    for bad in ("http://[bad", "http://a[b]c/", "//[::1"):
        flag = tmp_path / "BLOCKED.flag"
        flag.unlink(missing_ok=True)
        with pytest.raises(bd.BlockedError):
            bd.BlockMonitor(data_dir=tmp_path, notify=lambda m: None).check(_block_obs(bad, html))
        assert flag.exists(), bad


def test_two_blocks_in_the_same_second_keep_both_evidence_files(tmp_path):
    html, status = PAGES["rate_limit_text_bare"]
    for _ in range(3):
        (tmp_path / "BLOCKED.flag").unlink(missing_ok=True)
        with pytest.raises(bd.BlockedError):
            bd.BlockMonitor(data_dir=tmp_path, notify=lambda m: None).check(_block_obs("https://forum.example/T", html))
    assert len(list((tmp_path / bd.EVIDENCE_DIR).glob("*.json"))) == 3


def test_the_flag_is_0600_even_with_a_permissive_umask_and_the_alert_row_needs_db_path(tmp_path):
    html, _ = PAGES["rate_limit_text_bare"]
    old = os.umask(0)
    try:
        with pytest.raises(bd.BlockedError):
            bd.BlockMonitor(data_dir=tmp_path, notify=lambda m: None).check(_block_obs("https://forum.example/T", html))
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "BLOCKED.flag").stat().st_mode) == 0o600
    import inspect
    from tools import run_monitor
    assert "BlockMonitor(data_dir=data_dir, db_path=args.db" in inspect.getsource(run_monitor.cmd_start)         # the session monitor writes the system_block alert row


def test_the_reply_acceptance_hook_ignores_a_real_blocked_flag(tmp_path, monkeypatch):
    """D-108: the owner's real data/BLOCKED.flag (present after the 2026-10-26 stop) failed the hook P8.5 because it read the real data dir. It must use its temp dir only."""
    import acceptance_hooks
    from core import config
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "realdata")
    (tmp_path / "realdata").mkdir()
    (tmp_path / "realdata" / "BLOCKED.flag").write_text("source=real\nreason=x\ntime=y\n")
    path = tmp_path / "h.db"
    db.init_db(path)
    out = acceptance_hooks.reply_twice(str(path), "t-77")
    assert out["sent"] == [True, False]                                           # sent once, never twice
