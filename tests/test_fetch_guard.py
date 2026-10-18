from urllib.parse import urlparse
"""Canonical guard tests (evidence for N5.M0): loopback only unless the gate/sample mode allows."""
import json

import pytest
import requests

from core import block_detector, config, fetch, rate_limiter, site_guard
from core.site_guard import RealSiteRefused

REAL = "https://darkforums.example"


def control(mock, **kw):
    requests.post(mock.base_url + "/__mock/control", json=kw, timeout=5)


def mock_log(mock):
    return requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]


# ---- pure guard ---------------------------------------------------------------------------
def test_site_base_url_is_always_the_mock(monkeypatch):
    monkeypatch.setenv("SITE_BASE_URL", "https://evil.example")
    import importlib
    importlib.reload(config)
    assert config.SITE_BASE_URL == "http://127.0.0.1:8765"


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/x", "http://localhost:8765/x", "http://[::1]:8765/x"])
def test_loopback_allowed(url, tmp_path):
    site_guard.check_url_allowed(url, data_dir=tmp_path)


@pytest.mark.parametrize("url", [REAL + "/x", "http://127.0.0.1.evil.example/x", "http://10.0.0.5/x",
                                 "http://127.0.0.1@evil.example/x", "ftp://127.0.0.1/x", "file:///etc/passwd"])
def test_non_loopback_refused(url, tmp_path):
    with pytest.raises(RealSiteRefused):
        site_guard.check_url_allowed(url, data_dir=tmp_path)


def test_gate_flag_opens_and_pilot_done_closes(tmp_path, monkeypatch):
    monkeypatch.setenv("SITE_REAL_BASE_URL", REAL)
    site_guard.write_signed_flag(tmp_path, "PILOT_GATE_OPEN.flag")
    site_guard.check_url_allowed(REAL + "/x", data_dir=tmp_path)
    (tmp_path / "PILOT_DONE.flag").write_text("x")
    with pytest.raises(RealSiteRefused):
        site_guard.check_url_allowed(REAL + "/x", data_dir=tmp_path)


def test_sample_mode_only_real_host_and_get(tmp_path, monkeypatch):
    monkeypatch.setenv("SITE_REAL_BASE_URL", REAL)
    site_guard.check_url_allowed(REAL + "/x", "GET", data_dir=tmp_path, sample_mode=True)
    with pytest.raises(RealSiteRefused):
        site_guard.check_url_allowed(REAL + "/x", "POST", data_dir=tmp_path, sample_mode=True)
    site_guard.check_url_allowed(REAL + "/login", "POST", data_dir=tmp_path, sample_mode=True, allow_login_post=True)
    with pytest.raises(RealSiteRefused):
        site_guard.check_url_allowed("https://other.example/x", "GET", data_dir=tmp_path, sample_mode=True)


def test_refused_before_any_browser_or_limiter(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("browser/limiter must not be reached")
    monkeypatch.setattr(fetch, "sync_playwright", boom)
    monkeypatch.setattr(rate_limiter, "wait_turn", boom)
    with pytest.raises(RealSiteRefused):
        fetch.fetch_page(REAL + "/x", data_dir=tmp_path)
    with pytest.raises(RealSiteRefused):
        fetch.fetch_page(REAL + "/x", method="POST", data={"a": "b"}, data_dir=tmp_path)


# ---- through the real browser layer against the mock ----------------------------------------
def test_get_loopback_works(site, mock):
    result = fetch.fetch_page(mock.base_url + "/member.php?action=login", data_dir=site)
    assert result.status == 200 and "<form" in result.html


def test_redirect_to_external_host_refused(site, mock):
    with pytest.raises(RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/redir?to=http://external.invalid/steal", data_dir=site)


def test_post_redirect_to_external_host_refused(site, mock):
    with pytest.raises(RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/redir?to=http://external.invalid/steal", method="POST", data={"a": "b"}, data_dir=site)


def test_redirect_within_loopback_is_followed(site, mock):
    result = fetch.fetch_page(mock.base_url + "/redir?to=" + mock.base_url + "/member.php?action=login", data_dir=site)
    assert "<form" in result.html and result.final_url.endswith("/member.php?action=login")


def test_images_and_external_subresources_are_never_fetched(site, mock, tmp_path):
    from adapters.darkforums import auth
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=site)
    control(mock, reset_log=True)
    fetch.fetch_page(mock.base_url + "/showthread.php?tid=5", session_path=path, data_dir=site, logged_in=True)
    assert not [e for e in mock_log(mock) if "leak_5.png" in e[1] or "tracker" in e[1]]


def test_reply_switch_gates_real_hosts_only_and_the_kill_flag_gates_all(site, mock, monkeypatch, tmp_path):
    kill = tmp_path / "KILL_REPLY.flag"
    monkeypatch.setitem(config.KILL_SWITCH_FILES, "reply", kill)
    monkeypatch.setattr(site_guard, "real_host", lambda: urlparse(REAL).hostname)  # the forum host the gate may open
    # a real-looking host with the gate open but the auto-reply switch OFF: refused before any network use
    site_guard.write_signed_flag(site, "PILOT_GATE_OPEN.flag")
    monkeypatch.setattr(fetch, "sync_playwright", lambda: (_ for _ in ()).throw(AssertionError("browser started")))
    with pytest.raises(fetch.SwitchOff):
        fetch.fetch_page(REAL + "/newreply.php", kind="reply", method="POST", data={}, data_dir=site)
    monkeypatch.undo()
    monkeypatch.setitem(config.KILL_SWITCH_FILES, "reply", kill)
    kill.write_text("x")  # the kill flag stops everything, replies on the mock included (KillFlagError = a block for every caller)
    with pytest.raises(block_detector.KillFlagError):
        fetch.fetch_page(mock.base_url + "/member.php", kind="reply", method="POST", data={}, data_dir=site)
    kill.unlink()
    assert fetch.fetch_page(mock.base_url + "/member.php", kind="reply", method="POST", data={}, data_dir=site).status == 200  # mock reply allowed


def test_blocked_flag_refuses_to_start(site, mock):
    (site / "BLOCKED.flag").write_text("source=mock")
    with pytest.raises(block_detector.BlockedError):
        fetch.fetch_page(mock.base_url + "/member.php?action=login", data_dir=site)
    assert not [e for e in mock_log(mock) if e[1].startswith("/member.php")]


@pytest.mark.parametrize("mode", ["403", "429", "captcha", "cloudflare"])
def test_block_modes_stop_everything(site, mock, mode):
    control(mock, mode=mode)
    sent = []
    monitor = block_detector.BlockMonitor(data_dir=site, notify=sent.append)
    with pytest.raises(block_detector.BlockedError):
        for _ in range(4):  # 403/429 need three in a row
            fetch.fetch_page(mock.base_url + "/member.php?action=login", data_dir=site, monitor=monitor)
    assert (site / "BLOCKED.flag").exists() and len(sent) == 1
    assert (site / "BLOCKED.flag").read_text().startswith("source=mock")


@pytest.mark.parametrize("url", [
    "http://evil.example\\@127.0.0.1:8765/p", "http://127.0.0.1:8765\\@evil.example/p", "http://127.0.0.1:8765/a b",
    "http://127.0.0.1:8765/\tx", "http://user@127.0.0.1:8765/p", "http://127.0.0.1:8765\x00.evil.example/p"])
def test_parser_differential_urls_refused_everywhere(url, site, mock):
    with pytest.raises(RealSiteRefused):
        site_guard.check_url_allowed(url, data_dir=site)
    control(mock, reset_log=True)
    with pytest.raises(RealSiteRefused):
        fetch.fetch_page(url, method="POST", data={"a": "b"}, data_dir=site)
    with pytest.raises(RealSiteRefused):
        fetch.fetch_page(url, data_dir=site)
    assert not mock_log(mock)


def test_redirect_hop_with_backslash_refused(site, mock):
    with pytest.raises(RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/redir?to=http://evil.example%5C@127.0.0.1:8765/p", method="POST", data={"a": "b"}, data_dir=site)


def test_context_never_connects_websockets_to_a_server(site, mock):
    control(mock, reset_log=True)
    with fetch.BrowserSession(None) as session:
        page = session.context.new_page()
        page.goto(mock.base_url + "/member.php?action=login")
        page.evaluate("() => { new WebSocket('ws://127.0.0.1:8765/ws'); }")
        page.wait_for_timeout(1000)
    assert not [e for e in mock_log(mock) if e[1].startswith("/ws")]


def test_session_file_is_private(site, mock, tmp_path):
    from adapters.darkforums import auth
    path = tmp_path / "s.json"
    auth.login(str(path), data_dir=site)
    assert (path.stat().st_mode & 0o777) == 0o600
