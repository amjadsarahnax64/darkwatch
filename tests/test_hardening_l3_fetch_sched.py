"""Hardening L3 (mutation testing): pins for fetch/browser options, the real-host counter, scheduler and live-monitor propagation rules.
All offline: fake Playwright objects, fake sources, fake clock; the mock server is used only where a real request is needed."""
import pytest

from core import block_detector, checkpoints, config, fetch, live_monitor, request_budget, site_guard
from tests.test_monitor import Clock, FakeSite, env, make_monitor  # noqa: F401  (env is a fixture)


# ---------------------------------------------------------------- fetch.py ------------------------------------------------------------
def test_reply_kill_switch_is_enforced_by_fetch_page_even_when_data_dir_differs(site, mock, tmp_path, monkeypatch):
    # FE01: guard_all_flags looks in data_dir; the config kill switch must still stop a reply request on its own
    flag = tmp_path / "elsewhere" / "KILL_REPLY.flag"
    flag.parent.mkdir()
    flag.write_text("x")
    monkeypatch.setitem(config.KILL_SWITCH_FILES, "reply", flag)
    with pytest.raises(fetch.SwitchOff):
        fetch.fetch_page(mock.base_url + "/redir?to=" + mock.base_url + "/", kind="reply", method="POST", data={"a": "b"}, data_dir=site)


class _Ctx:
    def route(self, *a, **k): pass
    def route_web_socket(self, *a, **k): pass
    def add_init_script(self, *a, **k): pass
    def close(self): pass


class _Browser:
    def __init__(self, rec): self.rec = rec
    def new_context(self, **kw):
        self.rec["context"] = kw
        return _Ctx()
    def close(self): pass


class _Chromium:
    def __init__(self, rec): self.rec = rec
    def launch(self, **kw):
        self.rec["launch"] = kw
        return _Browser(self.rec)


class _PW:
    def __init__(self, rec): self.chromium = _Chromium(rec)
    def stop(self): pass


def test_browser_session_options_block_service_workers_downloads_and_webrtc(monkeypatch):
    # FE11, FE12: pin the hardening options of the browser context (a page must not install a service worker, save a file, or use WebRTC UDP)
    rec = {}
    monkeypatch.setattr(fetch, "sync_playwright", lambda: type("S", (), {"start": staticmethod(lambda: _PW(rec))})())
    with fetch.BrowserSession(None):
        pass
    assert rec["context"]["service_workers"] == "block" and rec["context"]["accept_downloads"] is False
    assert "--force-webrtc-ip-handling-policy=disable_non_proxied_udp" in rec["launch"]["args"]


class _Resp:
    def __init__(self, status=200, headers=None): self.status, self.headers = status, headers or {}
    def text(self): return "<html><body>ok</body></html>"
    def body(self): return b"<html><body>ok</body></html>"


class _Page:
    def __init__(self, session, violate): self.session, self.violate, self.url = session, violate, "http://127.0.0.1/x"
    def goto(self, url, **kw):
        if self.violate:
            self.session.violations.append("sub-navigation to a refused host")  # e.g. an iframe: goto itself does not fail
        return _Resp()
    def content(self): return "<html><body>ok</body></html>"
    def close(self): pass


class _FakeSession:
    def __init__(self, violate=False):
        self.violations, self.size_errors, self.violate = [], [], violate
        outer = self
        self.context = type("C", (), {"route": lambda s, *a, **k: None, "unroute": lambda s, *a, **k: None,
                                      "new_page": lambda s: _Page(outer, outer.violate)})()


def test_a_refused_navigation_recorded_by_the_route_guard_fails_the_fetch_even_if_goto_succeeds(site):
    # FE10 (control first: a clean page is returned)
    ok = fetch.fetch_page("http://127.0.0.1:%d/x" % config.MOCK_PORT, session=_FakeSession(False), data_dir=site)
    assert ok.status == 200
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page("http://127.0.0.1:%d/x" % config.MOCK_PORT, session=_FakeSession(True), data_dir=site)


def test_post_redirect_chain_is_bounded(site):
    # FE14: a redirect loop is cut after MAX_REDIRECT_HOPS, not followed hundreds of times
    calls = []

    class Req:
        def post(self, url, form=None, max_redirects=0, headers=None):
            calls.append(url)
            return type("R", (), {"status": 302, "headers": {"location": "/again"}, "text": lambda s: "", "body": lambda s: b""})()
        get = post
    session = type("S", (), {"context": type("C", (), {"request": Req()})()})()
    with pytest.raises(site_guard.RealSiteRefused, match="too many redirects"):
        fetch._post_with_hops(session, "http://127.0.0.1:%d/loop" % config.MOCK_PORT, {"a": "b"}, site, False, False)
    assert fetch.MAX_REDIRECT_HOPS <= 5 and len(calls) <= fetch.MAX_REDIRECT_HOPS + 1


class _Req:
    def __init__(self, url, method="GET"): self.url, self.method, self.resource_type, self.headers = url, method, "document", {}
    def is_navigation_request(self): return True


class _Route:
    def __init__(self, url): self.request, self.log = _Req(url), []
    def fetch(self, max_redirects=0, headers=None, timeout=None): return _Resp(200, {})
    def fulfill(self, response=None): self.log.append("fulfill")
    def abort(self): self.log.append("abort")


def _handler(data_dir):
    holder = {}
    session = type("S", (), {"violations": [], "size_errors": [], "context": type("C", (), {"route": lambda s, pattern, h: holder.update(h=h)})()})()
    fetch._install_route_guard(session, data_dir, False, False)
    return holder["h"]


def test_route_guard_counts_requests_to_a_real_host_but_not_loopback(tmp_path, monkeypatch):
    # FE08 / SG16: the real-host counter must be 0 for loopback traffic and 1 per request that really goes to the forum host
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    site_guard.write_signed_flag(tmp_path, "PILOT_GATE_OPEN.flag")
    handler = _handler(tmp_path)
    route = _Route("http://127.0.0.1:%d/x" % config.MOCK_PORT)
    handler(route)
    assert route.log == ["fulfill"] and request_budget.count_real(tmp_path)[0] == 0
    route = _Route("https://forum.example/Forum-Databases")
    handler(route)
    assert route.log == ["fulfill"] and request_budget.count_real(tmp_path)[0] == 1
    other = _Route("https://evil.example/")
    handler(other)
    assert other.log == ["abort"] and request_budget.count_real(tmp_path)[0] == 1  # refused: never counted, never sent


def test_note_real_request_counts_only_non_loopback_hosts(tmp_path):
    site_guard.note_real_request("http://127.0.0.1:%d/" % config.MOCK_PORT, tmp_path)
    site_guard.note_real_request("http://localhost/", tmp_path)
    assert request_budget.count_real(tmp_path)[0] == 0
    site_guard.note_real_request("https://forum.example/", tmp_path)
    assert request_budget.count_real(tmp_path)[0] == 1


# ---------------------------------------------------------------- block detector pins ------------------------------------------------
@pytest.mark.parametrize("name", ["captcha", "imagestring", "g-recaptcha-response", "cf-turnstile-response"])
def test_every_known_captcha_input_name_is_a_block(name):
    html = f"<html><body><form><input type='text' name='{name}'></form></body></html>"
    assert block_detector.BlockDetector().observe({"status": 200, "url": "http://127.0.0.1/x", "final_url": "http://127.0.0.1/x", "html": html})["blocked"]


@pytest.mark.parametrize("cls", ["g-recaptcha", "h-captcha", "cf-turnstile"])
def test_every_known_captcha_widget_class_is_a_block(cls):
    html = f"<html><body><div class='{cls}' data-sitekey='x'></div></body></html>"
    assert block_detector.BlockDetector().observe({"status": 200, "url": "http://127.0.0.1/x", "final_url": "http://127.0.0.1/x", "html": html})["blocked"]


# ---------------------------------------------------------------- scheduler ------------------------------------------------------------
def test_a_stop_request_inside_a_cycle_ends_the_monitor_cleanly_not_as_a_failed_cycle(env):
    # SC15: MonitorStop raised by the guard inside a cycle must propagate, never be counted as a failure (and never raise a failure alert)
    conn, _, tmp = env

    def cycle(guard):
        raise live_monitor.MonitorStop("stop requested")
    mon, clock, alerts = make_monitor(tmp, conn, cycle, failure_limit=1)
    reason = mon.run(max_cycles=3)
    assert reason == "stopped: stop requested" and not alerts
    assert checkpoints.get(conn, "monitor_failures", "0") in ("0", 0, None)


def test_failure_backoff_grows_5_10_20_minutes(env):
    # SC05, SC23: the wait after the n-th failed cycle is at least backoff[n-1] MINUTES, even if the regular interval is tiny
    conn, _, tmp = env
    times = []

    def cycle(guard):
        times.append(clock.now)
        raise RuntimeError("transient")
    mon, clock, alerts = make_monitor(tmp, conn, cycle, interval=10, jitter=0, failure_limit=4, backoff_minutes=(5, 10, 20), first_delay_max=0)
    mon.run(max_cycles=4)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert len(gaps) == 3 and gaps[0] >= 300 and gaps[1] >= 600 and gaps[2] >= 1200
    assert gaps[0] < 600 and gaps[1] < 1200  # and not longer than the schedule says


# ---------------------------------------------------------------- live monitor ---------------------------------------------------------
@pytest.mark.parametrize("exc", [block_detector.BlockedError("captcha"), site_guard.RealSiteRefused("host"), request_budget.BudgetExhausted("hour", 5),
                                 live_monitor.MonitorStop("stop")])
def test_a_fatal_error_inside_process_new_propagates_out_of_the_cycle(env, exc):
    # LM09: analysis is not allowed to swallow a block / refusal / budget / stop request
    conn, site, _ = env
    fake = FakeSite([[2, 1]])

    def process_new(c, ids):
        raise exc
    with pytest.raises(type(exc)):
        live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, process_new=process_new)
    # control: an ordinary error is recorded and the cycle ends normally
    fake2 = FakeSite([[4, 3]])
    result = live_monitor.run_cycle(conn, site, fake2.list_source, fake2.thread_source, process_new=lambda c, ids: 1 / 0)
    assert ("process_new", "ZeroDivisionError") in result.errors
