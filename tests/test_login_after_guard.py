"""D-069: the login path after the D-068 guard tightening, proven against the local mock with the pilot gate OPEN.
The mock is made to look like the "real forum host" (loopback check off, real_host = the mock host) so the gate-open branch of the guard is the code under test."""
import pytest
import requests

from adapters.darkforums import auth
from core import fetch, rate_limiter, request_budget, site_guard

MOCK_HOST = "127.0.0.1"


@pytest.fixture
def gate(site, mock, monkeypatch):
    monkeypatch.setattr(site_guard, "is_loopback_host", lambda host: False)
    monkeypatch.setattr(site_guard, "real_host", lambda: MOCK_HOST)
    site_guard.write_signed_flag(site, site_guard.GATE_FLAG)
    rate_limiter.configure(site, scale=0.0, pilot_cap=25)
    assert site_guard.gate_open(site)
    return site


def state(mock):
    return requests.get(mock.base_url + "/__mock/state").json()


def ledger_methods(data_dir):
    if not site_guard.ledger_path(data_dir).is_file():                 # no ledger file = no request ever left
        return []
    return [r.get("method") for r in site_guard.ledger_read(data_dir) if r.get("method")]


def test_a_the_legitimate_login_post_passes_with_the_gate_open(gate, mock, tmp_path):
    path = str(tmp_path / "s.json")
    assert auth.login(path, data_dir=gate, notify=lambda m: None) is True
    assert state(mock)["login_posts"] == 1
    assert ledger_methods(gate).count("POST") == 1                      # the POST went out through the ledgered path
    assert request_budget.total_used(gate, "pilot") == 2                # login page GET + login POST


def test_a_the_login_post_without_the_login_flag_is_refused_with_the_gate_open(gate, mock):
    with pytest.raises(site_guard.RealSiteRefused, match="login / reply layer"):
        fetch.fetch_page(mock.base_url + "/member.php", method="POST", data={"x": "y"}, data_dir=gate, pace=False)
    assert state(mock)["login_posts"] == 0


def test_b_a_stale_session_triggers_exactly_one_relogin_counted_in_both_caps(gate, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=gate, notify=lambda m: None)
    requests.post(mock.base_url + "/__mock/control", json={"expire_sessions": True})
    used_before, posts_before = request_budget.total_used(gate, "pilot"), state(mock)["login_posts"]
    status = auth.ensure_session(path, data_dir=gate, notify=lambda m: None)
    assert status.valid and status.message == "re-logged in"
    assert state(mock)["login_posts"] - posts_before == 1               # ONE login attempt, no retry loop
    assert request_budget.total_used(gate, "pilot") - used_before == 3  # session check GET + login page GET + login POST: all counted against the 25
    assert auth.login_failures(gate) == 0                               # success resets the login-cap counter


def test_b_a_failed_relogin_counts_one_against_the_login_cap_of_3(gate, mock, tmp_path, monkeypatch):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=gate, notify=lambda m: None)
    requests.post(mock.base_url + "/__mock/control", json={"expire_sessions": True})
    monkeypatch.setenv("SITE_PASSWORD", "wrong-value")
    posts_before = state(mock)["login_posts"]
    with pytest.raises(auth.LoginNeedsManual):
        auth.ensure_session(path, data_dir=gate, notify=lambda m: None)
    assert state(mock)["login_posts"] - posts_before == 1               # rejected credentials: never retried
    assert auth.login_failures(gate) == 1


def test_b_the_pilot_cap_of_25_stops_the_relogin_too(gate, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=gate, notify=lambda m: None)
    requests.post(mock.base_url + "/__mock/control", json={"expire_sessions": True})
    rate_limiter.configure(gate, scale=0.0, pilot_cap=request_budget.total_used(gate, "pilot") + 1)   # room for the session check only
    posts_before = state(mock)["login_posts"]
    with pytest.raises(Exception) as exc:
        auth.ensure_session(path, data_dir=gate, notify=lambda m: None)
    assert "Cap" in type(exc.value).__name__ or "Budget" in type(exc.value).__name__
    assert state(mock)["login_posts"] == posts_before                   # the cap stopped it before the POST


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_c_any_other_write_to_the_forum_host_is_still_refused(gate, mock, method):
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/thread.php?id=1", kind="read", method=method, data={"a": "b"}, data_dir=gate, pace=False)
    assert state(mock)["login_posts"] == 0 and ledger_methods(gate) == []


def test_c_the_login_flag_does_not_open_other_methods_on_the_login_path(gate, mock):
    for method in ("PUT", "PATCH", "DELETE"):
        with pytest.raises(ValueError):                                  # fetch_page supports GET/POST only; the guard let the login flag through, the method table stops it
            fetch.fetch_page(mock.base_url + "/member.php", method=method, allow_login_post=True, data_dir=gate, pace=False)
    assert ledger_methods(gate) == []


def test_d_a_stale_cookie_is_not_a_block(gate, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=gate, notify=lambda m: None)
    requests.post(mock.base_url + "/__mock/control", json={"expire_sessions": True})
    status = auth.check_session(path, data_dir=gate)
    assert status.valid is False and "expired" in status.message
    assert not list(gate.glob("BLOCKED*.flag"))                          # logged_in=False on the health check: the login-redirect rule cannot fire
    auth.ensure_session(path, data_dir=gate, notify=lambda m: None)
    assert not list(gate.glob("BLOCKED*.flag"))


def test_a_manual_login_form_submit_passes_with_the_gate_open(gate, mock, tmp_path):
    from scripts import login_manual

    def owner_logs_in(page):  # stands in for the owner typing in the visible browser
        page.fill("input[name=username]", "mockuser")
        page.fill("input[name=password]", "mock-credential-1")
        page.click("button")
        page.wait_for_load_state()
    path = login_manual.run(session_path=str(tmp_path / "manual.json"), headless=True, on_ready=owner_logs_in, data_dir=gate)
    assert state(mock)["login_posts"] == 1
    assert auth.check_session(path, data_dir=gate).valid
