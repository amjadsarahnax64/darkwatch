"""D-111 (session s20261026T152012Z: both cycles failed with HTTP 503 and nothing said why): evidence for EVERY 4xx / 5xx document response, header markers, the 5xx rules
(challenge or rate-limit markers = block; plain 5xx = transient; 2 consecutive failed 5xx cycles = safe stop that honours Retry-After), the session check that no longer calls a 503 'valid',
and a summary that cannot make a failed run look clean."""
import json
import random
import stat
import time

import pytest
import requests

from adapters.darkforums import auth
from core import block_detector as bd
from core import config, db, fetch, rate_limiter, scheduler, site_guard
from tests.test_monitor import Clock


# ---------------------------------------------------------------- helpers
def test_safe_headers_keeps_only_the_identifying_ones_and_never_cookies_or_locations():
    raw = {"Server": "cloudflare", "Set-Cookie": "a=1", "Cookie": "b=2", "Location": "/x?token=1", "Authorization": "Bearer x", "Retry-After": "120", "CF-Ray": "abc-FRA",
           "X-DDoS-Guard-Id": "q", "X-RateLimit-Remaining": "0", "Content-Type": "text/html", "X-Something-Else": "no", "X-Real-IP": "1.2.3.4"}
    out = bd.safe_headers(raw)
    assert out == {"cf-ray": "abc-FRA", "content-type": "text/html", "retry-after": "120", "server": "cloudflare", "x-ddos-guard-id": "q", "x-ratelimit-remaining": "0"}
    assert bd.safe_headers(None) == {} and bd.safe_headers("garbage") == {}
    assert len(bd.safe_headers({"server": "x" * 500})["server"]) == 120 and "\x1b" not in bd.safe_headers({"server": "a\x1bb"})["server"]


def test_retry_after_is_read_as_seconds_or_a_date_and_capped():
    assert bd.retry_after_seconds({"retry-after": "120"}) == 120.0 and bd.retry_after_seconds({}) is None and bd.retry_after_seconds({"retry-after": "soon"}) is None
    assert bd.retry_after_seconds({"retry-after": "999999"}) == config.RETRY_AFTER_MAX_S
    assert bd.retry_after_seconds({"retry-after": "-5"}) == 0.0
    future = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(time.time() + 300))
    assert 200 <= bd.retry_after_seconds({"retry-after": future}) <= 300


def test_header_markers_only_count_on_error_responses():
    assert bd.header_markers({"cf-mitigated": "challenge"}, 503) == ["header:cf-mitigated"]
    assert bd.header_markers({"cf-mitigated": "challenge"}, 200) == []
    assert bd.header_markers({"x-ratelimit-remaining": "0"}, 503) == ["header:ratelimit-exhausted"] and bd.header_markers({"x-ratelimit-remaining": "7"}, 503) == []
    assert bd.header_markers({"retry-after": "120", "server": "cloudflare"}, 503) == []         # server name / Retry-After alone are NOT markers


def test_http_evidence_has_status_headers_length_markers_a_masked_excerpt_and_no_query():
    html = "<html><head><title>Unavailable</title></head><body>Service down. Contact victim@example.com or +970599123456. Too many requests.</body></html>"
    ev = bd.http_evidence(html, 503, {"server": "edge", "retry-after": "60", "set-cookie": "s=1"}, {"final_url": "https://forum.example/Forum-Databases?page=1&token=SECRET", "ledger_id": "abc", "subresources": 11})
    assert ev["status"] == 503 and ev["headers"] == {"retry-after": "60", "server": "edge"} and ev["retry_after_s"] == 60.0 and ev["body_len"] == len(html)
    assert "chrome_text:too_many_requests" in ev["markers"] and ev["rule"].startswith("http_503:chrome_text:too_many_requests")
    assert "victim@example.com" not in ev["excerpt"] and "599123456" not in ev["excerpt"] and len(ev["excerpt"]) <= 160
    assert ev["path"] == "/Forum-Databases" and "SECRET" not in json.dumps(ev) and len(ev["sha256"]) == 64 and ev["ledger_id"] == "abc" and ev["subresources"] == 11
    plain = bd.http_evidence("<html><body>Maintenance</body></html>", 502, {}, {})
    assert plain["markers"] == [] and plain["rule"] == "http_502:no_markers"


# ---------------------------------------------------------------- the block rule on error responses
def observe(status, headers=None, html="<html><body>The service is temporarily unavailable.</body></html>"):
    return bd.BlockDetector().observe({"status": status, "url": "https://f/x", "final_url": "https://f/x", "html": html, "logged_in": True, "headers": headers or {}})


def test_a_plain_5xx_is_not_a_block_even_with_retry_after_and_a_cdn_server_header():
    for status in (500, 502, 503, 504):
        assert observe(status, {"server": "cloudflare", "retry-after": "120", "cf-ray": "abc-FRA"})["blocked"] is False


def test_an_error_response_with_challenge_or_rate_limit_markers_is_a_block():
    r = observe(503, {"cf-mitigated": "challenge"})
    assert r["blocked"] and r["reason"] == "challenge_or_block_page" and r["evidence"]["rule"] == "header:cf-mitigated" and r["evidence"]["part"] == "headers"
    r = observe(503, {"x-ratelimit-remaining": "0"})
    assert r["blocked"] and r["reason"] == "rate_limit_headers" and r["evidence"]["rule"] == "header:ratelimit-exhausted"
    assert observe(503, {}, "<html><head><title>Just a moment...</title></head><body>x</body></html>")["blocked"]
    assert observe(503, {}, "<html><body>Too many requests</body></html>")["blocked"]
    assert observe(200, {"cf-mitigated": "challenge", "x-ratelimit-remaining": "0"})["blocked"] is False        # headers count only on status >= 400


# ---------------------------------------------------------------- the session check: a 503 is neither valid nor expired
def test_a_503_page_that_carries_the_logged_in_marker_is_not_a_valid_session_and_never_triggers_a_re_login(tmp_path, monkeypatch):
    session = tmp_path / "s.json"
    session.write_text("{}")
    marker = auth.selectors.load()["logged_in_marker"]
    page = fetch.FetchResult(503, "u", "u", f"<html><body>{marker} temporarily unavailable</body></html>", headers={"retry-after": "90"})
    monkeypatch.setattr(fetch, "fetch_page", lambda *a, **k: page)
    with pytest.raises(fetch.HttpStatusError) as exc:
        auth.check_session(str(session), base_url="http://127.0.0.1:1", data_dir=tmp_path)
    assert exc.value.status == 503 and exc.value.retry_after_s == 90.0
    page.status = 200
    assert auth.check_session(str(session), base_url="http://127.0.0.1:1", data_dir=tmp_path).valid is True       # unchanged for a normal page


# ---------------------------------------------------------------- the scheduler: 2 consecutive failed 5xx cycles stop safely, Retry-After is honoured
@pytest.fixture
def env(tmp_path):
    path = tmp_path / "e.db"
    db.init_db(path)
    conn = db.connect(path)
    yield conn, tmp_path
    conn.close()


def run_cycles(env, outcomes, **kw):
    conn, tmp = env
    clock = Clock()
    alerts, it = [], iter(outcomes)

    def cycle(guard):
        item = next(it)
        if isinstance(item, Exception):
            raise item
        return item
    mon = scheduler.Monitor(tmp, conn, cycle, clock=clock.time, sleep=clock.sleep, notify=alerts.append, rng=random.Random(5), interval=60, first_delay_max=0, **kw)
    reason = mon.run(max_cycles=len(outcomes))
    return reason, clock, alerts, mon


def e503(retry_after=None):
    return fetch.HttpStatusError("HTTP 503", status=503, retry_after_s=retry_after)


def test_two_consecutive_failed_503_cycles_stop_the_monitor_safely_without_a_block(env):
    conn, tmp = env
    reason, clock, alerts, _ = run_cycles(env, [e503(), e503(), {}])
    assert reason.startswith("stopped: site unavailable (HTTP 503 in 2 consecutive failed cycles") and "not a block" in reason
    assert not (tmp / "BLOCKED.flag").exists()
    row = conn.execute("SELECT alert_type, severity, message FROM alerts").fetchone()
    assert tuple(row[:2]) == ("script_stopped", "normal") and "site unavailable" in row[2] and len(alerts) == 1      # the existing alert type (its CHECK list has no new value; no schema change)


def test_a_success_between_two_503_cycles_resets_the_count_and_other_failures_do_not_count(env):
    conn, tmp = env
    reason, *_ = run_cycles(env, [e503(), {}, e503(), {}])
    assert reason == "max cycles"
    reason, *_ = run_cycles(env, [e503(), fetch.HttpStatusError("HTTP 404", status=404), e503()])        # a 404 is a different failure: the 503 streak restarts
    assert reason == "max cycles" or reason.startswith("stopped: 3 failed")
    reason, *_ = run_cycles(env, [e503(), RuntimeError("proxy down"), e503()])
    assert not reason.startswith("stopped: site unavailable")


def test_a_failed_5xx_cycle_waits_at_least_as_long_as_retry_after_but_never_more_than_the_cap(env):
    _, clock, _, _ = run_cycles(env, [e503(retry_after=900), {}])
    assert sum(clock.slept) >= 900                                                           # interval 60 s, backoff 5 min: the site's 15 minutes win
    _, clock2, _, _ = run_cycles(env, [e503(retry_after=10 * config.RETRY_AFTER_MAX_S), {}])
    assert config.RETRY_AFTER_MAX_S <= sum(clock2.slept) <= config.RETRY_AFTER_MAX_S + 300      # capped at RETRY_AFTER_MAX_S
    _, clock3, _, _ = run_cycles(env, [e503(retry_after=None), {}])
    assert 300 <= sum(clock3.slept) < 900                                                    # without Retry-After the old backoff (5 min) applies


# ---------------------------------------------------------------- the whole path in real Chromium against the mock
@pytest.fixture
def chromium_http(site, mock, monkeypatch):
    monkeypatch.setattr(site_guard, "is_loopback_host", lambda host: False)
    monkeypatch.setattr(site_guard, "real_host", lambda: "127.0.0.1")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    monkeypatch.setenv("DARKWATCH_LEDGER_PHASE", "session:he")
    site_guard.write_signed_flag(site, site_guard.SESSION_GATE_FLAG, {"session_id": "he"})
    site_guard.activate_session("he")
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "mode": "normal", "total_pages": 1}, timeout=5)
    rate_limiter.configure(site, scale=0.0, pilot_cap=60, cap_kind="session:he")
    session_path = str(site / "s.json")
    auth.login(session_path, data_dir=site, notify=lambda m: None)
    yield site, mock, session_path
    rate_limiter.configure(None)
    requests.post(mock.base_url + "/__mock/control", json={"mode": "normal", "total_pages": 3}, timeout=5)


def evidence_files(site):
    return sorted((site / "block_evidence").glob("*.json"))


def test_chromium_plain_503_gives_evidence_a_transient_error_and_no_block(chromium_http):
    site, mock, session_path = chromium_http
    requests.post(mock.base_url + "/__mock/control", json={"mode": "503_plain"}, timeout=5)
    monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    result = fetch.fetch_page(mock.base_url + "/Forum-Databases?page=1&token=SECRETQUERY", session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)
    assert result.status == 503 and result.headers.get("retry-after") == "120" and "set-cookie" not in result.headers
    with pytest.raises(fetch.HttpStatusError) as exc:
        fetch.require_ok(result)
    assert exc.value.status == 503 and exc.value.retry_after_s == 120.0
    assert not (site / "BLOCKED.flag").exists()
    [path] = evidence_files(site)
    assert "http503" in path.name and stat.S_IMODE(path.stat().st_mode) == 0o600
    ev = json.loads(path.read_text())
    assert ev["kind"] == "http_error" and ev["status"] == 503 and ev["markers"] == [] and ev["rule"] == "http_503:no_markers"
    assert "mock-edge" in ev["headers"]["server"] and ev["headers"]["cf-ray"] == "abc123-FRA" and ev["headers"]["retry-after"] == "120"
    raw = path.read_text()
    assert "SECRETVALUE" not in raw and "secretcookie" not in raw and "SECRETQUERY" not in raw and "victim@example.com" not in raw and ev["path"] == "/Forum-Databases"
    assert ev["ledger_id"] and isinstance(ev["subresources"], int) and ev["body_len"] > 100 and len(ev["excerpt"]) <= 160 and len(ev["sha256"]) == 64


def test_chromium_503_with_a_cf_mitigated_header_or_a_challenge_body_is_a_block(chromium_http):
    site, mock, session_path = chromium_http
    for mode, rule in (("503_cfmitigated", "header:cf-mitigated"), ("503_challenge_body", "markup")):
        (site / "BLOCKED.flag").unlink(missing_ok=True)
        requests.post(mock.base_url + "/__mock/control", json={"mode": mode}, timeout=5)
        monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
        with pytest.raises(bd.BlockedError):
            fetch.fetch_page(mock.base_url + "/Forum-Databases?page=1", session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)
        assert (site / "BLOCKED.flag").exists()
    kinds = {json.loads(p.read_text())["kind"] if "kind" in json.loads(p.read_text()) else "block" for p in evidence_files(site)}
    assert "http_error" in kinds                                                                   # the http evidence is written for blocking 5xx answers too


def test_chromium_a_429_with_retry_after_is_still_a_block_and_has_http_evidence(chromium_http):
    site, mock, session_path = chromium_http
    requests.post(mock.base_url + "/__mock/control", json={"mode": "429_retry_after"}, timeout=5)
    monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    with pytest.raises(bd.BlockedError):
        fetch.fetch_page(mock.base_url + "/Forum-Databases?page=1", session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)
    assert (site / "BLOCKED.flag").exists() and any(json.loads(p.read_text()).get("status") == 429 for p in evidence_files(site))


# ---------------------------------------------------------------- the summary of a failed run
def test_the_summary_says_cycles_failed_with_the_reason_and_that_no_list_was_read(tmp_path):
    from tools import run_session
    path = tmp_path / "s.db"
    db.init_db(path)
    c = db.connect(path)
    from core import dedup
    dedup.ensure_site(c)
    for started in ("2026-10-26 15:22:56", "2026-10-26 15:50:03"):
        c.execute("INSERT INTO scrape_runs (site_id, mode, started_at, finished_at, status, error_log) VALUES (1, 'live', ?, ?, 'failed', ?)", (started, started, json.dumps({"note": "HttpStatusError: HTTP 503"})))
    c.commit()
    c.close()
    since = time.mktime(time.strptime("2026-10-26 15:00:00", "%Y-%m-%d %H:%M:%S")) - time.timezone
    n = run_session._db_numbers(str(path), "s1", since)
    assert n["cycles_failed"] == 2 and n["cycles_ok"] == 0 and n["lists_read"] == 0 and n["fail_reasons"] == {"HttpStatusError: HTTP 503": 2}
    args = type("A", (), {"minutes": 60, "leaks": 5, "reads": 40, "pages": 1, "watch": False, "db": str(path)})()
    text = run_session.summary(args, tmp_path, "s1", since, "stopped: site unavailable (HTTP 503 in 2 consecutive failed cycles; not a block)", 0)[0]
    assert "دورات فاشلة: 2 (HttpStatusError: HTTP 503 ×2)" in text and "no list was read" in text and "مش جلسة نظيفة" in text
    assert "أشياء غير عادية: ما في" not in text and "ولا قائمة انقرت" in text


def test_a_run_with_a_completed_cycle_reports_the_lists_read_and_zero_failures(tmp_path):
    from tools import run_session
    path = tmp_path / "s.db"
    db.init_db(path)
    c = db.connect(path)
    from core import dedup
    dedup.ensure_site(c)
    c.execute("INSERT INTO scrape_runs (site_id, mode, started_at, finished_at, status, leaks_found, leaks_new, error_log) VALUES (1, 'live', '2026-10-26 15:22:56', '2026-10-26 15:23:00', 'completed', 20, 0, '{\"errors\": []}')")
    c.commit()
    c.close()
    since = time.mktime(time.strptime("2026-10-26 15:00:00", "%Y-%m-%d %H:%M:%S")) - time.timezone
    args = type("A", (), {"minutes": 60, "leaks": 5, "reads": 40, "pages": 1, "watch": False, "db": str(path)})()
    text = run_session.summary(args, tmp_path, "s1", since, "finished: ok", 0)[0]
    assert "دورات فاشلة: 0 (ولا واحدة)" in text and "قوائم انقرت: 1" in text and "no list was read" not in text


def test_a_cycle_ended_on_purpose_by_a_cap_is_not_counted_as_a_failed_read_but_still_says_no_list_was_read(tmp_path):
    from core import dedup
    from tools import run_session
    path = tmp_path / "s.db"
    db.init_db(path)
    c = db.connect(path)
    dedup.ensure_site(c)
    c.execute("INSERT INTO scrape_runs (site_id, mode, started_at, finished_at, status, error_log) VALUES (1, 'live', '2026-10-26 15:22:56', '2026-10-26 15:23:00', 'failed', ?)",
              (json.dumps({"note": "PilotCapReached: the pilot cap of 3 reads is used up"}),))
    c.commit()
    c.close()
    since = time.mktime(time.strptime("2026-10-26 15:00:00", "%Y-%m-%d %H:%M:%S")) - time.timezone
    n = run_session._db_numbers(str(path), "s1", since)
    assert n["cycles_failed"] == 0 and n["cycles_stopped"] == 1 and n["lists_read"] == 0
    text = run_session.summary(type("A", (), {"minutes": 60, "leaks": 5, "reads": 3, "pages": 1, "watch": False, "db": str(path)})(), tmp_path, "s1", since, "finished: session complete", 0)[0]
    assert "no list was read" in text and "دورات فاشلة: 0" in text


# ---------------------------------------------------------------- audit D-112 follow-ups
def test_the_evidence_excerpt_never_contains_the_navigation_username_script_text_tokens_or_control_characters():
    html = ("<html><head><title>Unavail\x1bable</title><script>var my_post_key = \"0123456789abcdef\"; var loginname=\"alice\";</script></head><body><div class='nav'>Welcome back, JohnDoe_Analyst. "
            "You have 3 unread messages</div><p>Authorization: Bearer abc.def.ghi</p></body></html>" + "<p>filler text</p>" * 300)
    ev = bd.http_evidence(html, 503, {}, {})
    assert "JohnDoe" not in ev["excerpt"] and "alice" not in ev["excerpt"] and "0123456789abcdef" not in ev["excerpt"] and "\x1b" not in ev["excerpt"] and ev["excerpt"] == "Unavailable"
    token = bd.http_evidence("<html><head><title>Bearer abc.def.ghi failed eyJhbGciOiJI.eyJzdWIiOiIx.sig</title></head><body></body></html>", 500, {}, {})
    assert "abc.def.ghi" not in token["excerpt"] and "eyJhbGci" not in token["excerpt"]
    bare = bd.http_evidence("<html><body>Maintenance, back soon.</body></html>", 503, {}, {})
    assert bare["excerpt"] == "Maintenance, back soon."                                      # a short bare page: its text
    no_title_themed = bd.http_evidence("<html><body><div>Welcome back, JohnDoe_Analyst</div>" + "<p>x</p>" * 400 + "</body></html>", 503, {}, {})
    assert no_title_themed["excerpt"] == ""                                                   # no error element and a long page: no excerpt at all rather than the nav


def test_the_headers_of_the_final_response_after_a_redirect_hop_decide_the_block(chromium_http):
    site, mock, session_path = chromium_http
    requests.post(mock.base_url + "/__mock/control", json={"mode": "503_cf_after_redirect"}, timeout=5)
    monitor = bd.BlockMonitor(data_dir=site, detector=bd.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    with pytest.raises(bd.BlockedError):
        fetch.fetch_page(mock.base_url + "/listredir?page=1", session_path=session_path, data_dir=site, monitor=monitor, logged_in=True)       # 302 -> 503 + cf-mitigated
    assert "rule=header:cf-mitigated" in (site / "BLOCKED.flag").read_text()
    ev = [json.loads(p.read_text()) for p in evidence_files(site)]
    assert any(e.get("kind") == "http_error" and e["status"] == 503 and e["headers"].get("cf-mitigated") == "challenge" for e in ev)


def test_a_4xx_answer_to_the_session_check_also_raises_and_is_not_a_valid_session(tmp_path, monkeypatch):
    session = tmp_path / "s.json"
    session.write_text("{}")
    marker = auth.selectors.load()["logged_in_marker"]
    for status in (404, 410, 500):
        monkeypatch.setattr(fetch, "fetch_page", lambda *a, _s=status, **k: fetch.FetchResult(_s, "u", "u", f"<html>{marker}</html>"))
        with pytest.raises(fetch.HttpStatusError) as exc:
            auth.check_session(str(session), base_url="http://127.0.0.1:1", data_dir=tmp_path)
        assert exc.value.status == status


def test_is_clean_end_requires_a_normal_exit_a_planned_reason_and_no_failed_run_without_a_list():
    from tools import run_session
    ok = {"cycles_failed": 0, "lists_read": 0}
    assert run_session.is_clean_end(0, "finished: session complete", ok) is True
    assert run_session.is_clean_end(1, "finished: session complete", ok) is False
    assert run_session.is_clean_end(0, "stopped: site unavailable (HTTP 503 ...)", ok) is False
    assert run_session.is_clean_end(0, "stopped: session time limit reached", {"cycles_failed": 2, "lists_read": 0}) is False         # failed cycles, no list: not clean
    assert run_session.is_clean_end(0, "stopped: session time limit reached", {"cycles_failed": 1, "lists_read": 2}) is True            # one failure but lists were read


def test_a_cycle_that_dies_at_the_session_check_leaves_a_failed_run_row_but_a_planned_stop_does_not(env):
    from core import dedup, live_monitor
    from core.monitor_cycle import make_cycle
    conn, tmp = env
    site = dedup.ensure_site(conn)

    def check_503():
        raise e503()

    def check_stop():
        raise live_monitor.MonitorStop("stop requested")
    list_source = lambda n: None             # noqa: E731 - never reached
    with pytest.raises(fetch.HttpStatusError):
        make_cycle(conn, site, list_source, list_source, data_dir=tmp, ensure_session=check_503)(lambda: None)
    with pytest.raises(live_monitor.MonitorStop):
        make_cycle(conn, site, list_source, list_source, data_dir=tmp, ensure_session=check_stop)(lambda: None)
    rows = conn.execute("SELECT status, error_log FROM scrape_runs").fetchall()
    assert len(rows) == 1 and rows[0][0] == "failed" and "HttpStatusError: HTTP 503 (at the session check)" in rows[0][1]


def test_a_new_supervised_session_starts_with_a_clean_failure_count(tmp_path, monkeypatch):
    from core import checkpoints, config as cfg
    from tools import run_monitor
    path = tmp_path / "m.db"
    db.init_db(path)
    c = db.connect(path)
    checkpoints.set(c, "monitor_failures", 2)                                             # left over from the 503 session
    c.close()

    class Stub:
        def __init__(self, *a, **k):
            pass

        def install_signal_handlers(self):
            pass

        def run(self, max_cycles=None):
            return "finished: stub"
    monkeypatch.setattr(run_monitor.scheduler, "Monitor", Stub)
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)             # run_monitor activates the session and configures the limiter for it: put both back (they are process-wide)
    try:
        assert run_monitor.main(["--start", "--session", "s1", "--db", str(path), "--data-dir", str(tmp_path), "--base-url", cfg.SITE_BASE_URL]) == 0
    finally:
        rate_limiter.configure(None)
    c = db.connect(path)
    assert checkpoints.get(c, "monitor_failures") in (0, "0")
    c.close()
