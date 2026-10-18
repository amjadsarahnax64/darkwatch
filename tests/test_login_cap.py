"""P5-C: the cap of 3 failed automatic logins is global (persisted), reset only by a success or a manual login."""
import pytest
import requests

from adapters.darkforums import auth
from core import request_budget


def posts(mock):
    return requests.get(mock.base_url + "/__mock/state").json()["login_posts"]


def test_three_failures_across_separate_calls_lock_automatic_login_until_a_success(site, mock, tmp_path, monkeypatch):
    path = str(tmp_path / "s.json")
    monkeypatch.setenv("SITE_PASSWORD", "wrong-value")
    for _ in range(3):  # three separate calls (= three runs / restarts), each fails once
        with pytest.raises(auth.LoginNeedsManual):
            auth.login(path, data_dir=site, notify=lambda m: None)
    assert posts(mock) == 3 and auth.login_failures(site) == 3
    with pytest.raises(auth.LoginNeedsManual, match="cap reached"):
        auth.login(path, data_dir=site, notify=lambda m: None)
    assert posts(mock) == 3  # the fourth call made NO request at all
    monkeypatch.setenv("SITE_PASSWORD", "mock-credential-1")
    with pytest.raises(auth.LoginNeedsManual):  # even with the right credentials: only the owner (manual login) lifts the cap
        auth.login(path, data_dir=site, notify=lambda m: None)
    assert posts(mock) == 3
    auth.reset_login_cap(site)  # what scripts/login_manual.py does after a manual login
    assert auth.login(path, data_dir=site, notify=lambda m: None) is True and auth.login_failures(site) == 0


def test_a_success_resets_the_counter(site, mock, tmp_path, monkeypatch):
    path = str(tmp_path / "s.json")
    monkeypatch.setenv("SITE_PASSWORD", "wrong-value")
    with pytest.raises(auth.LoginNeedsManual):
        auth.login(path, data_dir=site, notify=lambda m: None)
    assert auth.login_failures(site) == 1
    monkeypatch.setenv("SITE_PASSWORD", "mock-credential-1")
    assert auth.login(path, data_dir=site, notify=lambda m: None) is True
    assert auth.login_failures(site) == 0


def test_the_counter_survives_in_the_budget_file_for_other_processes(site):
    request_budget.bump_total(site, auth.LOGIN_FAIL_KEY)
    request_budget.bump_total(site, auth.LOGIN_FAIL_KEY)
    assert request_budget.total_used(site, auth.LOGIN_FAIL_KEY) == 2
    request_budget.reset_total(site, auth.LOGIN_FAIL_KEY)
    assert request_budget.total_used(site, auth.LOGIN_FAIL_KEY) == 0


def test_manual_login_clears_the_cap(site, mock, tmp_path):
    from scripts import login_manual
    for _ in range(3):
        request_budget.bump_total(site, auth.LOGIN_FAIL_KEY)

    def owner_logs_in(page):
        page.fill("input[name=username]", "mockuser")
        page.fill("input[name=password]", "mock-credential-1")
        page.click("button")
        page.wait_for_load_state()

    login_manual.run(session_path=str(tmp_path / "manual.json"), headless=True, on_ready=owner_logs_in, data_dir=site)
    assert auth.login_failures(site) == 0
