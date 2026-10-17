import json
import os

import pytest
import requests

from adapters.darkforums import auth
from core import block_detector, db, fetch


def control(mock, **kw):
    requests.post(mock.base_url + "/__mock/control", json=kw, timeout=5)


def test_login_saves_session_and_headless_reuse_works(site, mock, tmp_path, capsys):
    path = str(tmp_path / "session.json")
    assert auth.login(path, data_dir=site) is True
    assert os.path.getsize(path) > 0 and json.load(open(path))["cookies"]
    status = auth.check_session(path, data_dir=site)  # fresh headless browser, no manual step
    assert status.valid, status.message
    out = capsys.readouterr()
    assert "mock-credential-1" not in out.out + out.err  # credentials never printed


def test_corrupt_or_missing_session_is_false_with_message(site, mock, tmp_path):
    assert auth.check_session(str(tmp_path / "none.json"), data_dir=site).valid is False
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    status = auth.check_session(str(bad), data_dir=site)
    assert status.valid is False and "corrupt" in status.message
    expired = tmp_path / "expired.json"
    expired.write_text(json.dumps({"cookies": [{"name": "mock_sid", "value": "deadbeef", "domain": "127.0.0.1",
                                                "path": "/", "expires": -1, "httpOnly": True, "secure": False, "sameSite": "Lax"}],
                                   "origins": []}))
    status = auth.check_session(str(expired), data_dir=site)
    assert status.valid is False and "expired" in status.message


def test_expired_session_relogs_in_automatically(site, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=site)
    control(mock, expire_sessions=True, reset_log=True)
    status = auth.ensure_session(path, data_dir=site)
    assert status.valid and status.message == "re-logged in"
    assert auth.check_session(path, data_dir=site).valid


def test_wrong_credentials_stop_without_retry(site, mock, tmp_path, monkeypatch):
    monkeypatch.setenv("SITE_PASSWORD", "wrong-value")
    sent = []
    with pytest.raises(auth.LoginNeedsManual):
        auth.login(str(tmp_path / "s.json"), data_dir=site, notify=sent.append)
    assert requests.get(mock.base_url + "/__mock/state").json()["login_posts"] == 1
    assert len(sent) == 1


def test_twofactor_stops_and_alerts(site, mock, tmp_path):
    control(mock, mode="twofactor")
    sent = []
    main_db = tmp_path / "main.db"
    db.init_db(main_db)
    with pytest.raises(auth.LoginNeedsManual, match="two-factor"):
        auth.login(str(tmp_path / "s.json"), data_dir=site, notify=sent.append, db_path=main_db)
    assert len(sent) == 1 and "login_manual" in sent[0]
    assert db.connect(main_db).execute("SELECT alert_type FROM alerts").fetchone()[0] == "script_stopped"
    assert not (site / "BLOCKED.flag").exists()


def test_captcha_is_a_block_not_a_retry(site, mock, tmp_path):
    control(mock, mode="captcha")
    sent = []
    monitor = block_detector.BlockMonitor(data_dir=site, notify=sent.append)
    with pytest.raises(block_detector.BlockedError):
        auth.login(str(tmp_path / "s.json"), data_dir=site, monitor=monitor)
    assert (site / "BLOCKED.flag").exists() and len(sent) == 1


def test_attempt_cap_is_three(site, mock, tmp_path, monkeypatch):
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        raise requests.ConnectionError("down")
    monkeypatch.setattr(fetch, "fetch_page", flaky)
    sent = []
    with pytest.raises(auth.LoginNeedsManual, match="3 attempts"):
        auth.login(str(tmp_path / "s.json"), data_dir=site, notify=sent.append, sleep=lambda s: None)
    assert len(calls) == auth.MAX_LOGIN_ATTEMPTS == 3 and len(sent) == 1


def test_missing_env_credentials(site, mock, tmp_path, monkeypatch):
    monkeypatch.delenv("SITE_USERNAME")
    monkeypatch.setattr(auth, "load_dotenv", lambda *a, **k: None)
    with pytest.raises(auth.LoginNeedsManual):
        auth.login(str(tmp_path / "s.json"), data_dir=site)


def test_login_manual_saves_session_on_the_mock(site, mock, tmp_path):
    from scripts import login_manual

    def owner_logs_in(page):  # stands in for the owner typing in the visible browser
        page.fill("input[name=username]", "mockuser")
        page.fill("input[name=password]", "mock-credential-1")
        page.click("button")
        page.wait_for_load_state()
    path = login_manual.run(session_path=str(tmp_path / "manual.json"), headless=True, on_ready=owner_logs_in, data_dir=site)
    assert os.path.getsize(path) > 0
    assert auth.check_session(path, data_dir=site).valid


def test_login_manual_refuses_real_host(site):
    from scripts import login_manual
    from core.site_guard import RealSiteRefused
    with pytest.raises(RealSiteRefused):
        login_manual.run(base_url="https://darkforums.example", session_path="x.json", headless=True, data_dir=site)


def test_verify_session_script(site, mock, tmp_path, monkeypatch):
    auth.login(str(tmp_path / "v.json"), data_dir=site)
    monkeypatch.setenv("SESSION_STORAGE_PATH", str(tmp_path / "v.json"))
    from scripts import verify_session  # noqa: F401  (import must not execute anything)
    assert auth.check_session().valid
