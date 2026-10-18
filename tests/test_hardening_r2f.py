"""Hardening round 2 (f): the monitor writes a log (L4-12) and browser errors never contain the session cookie (L2-10)."""
import json
import os
import subprocess
import sys
import time

import pytest

from core import config, fetch, scheduler

MOCK_CRED = {"SITE_USERNAME": "mockuser", "SITE_PASSWORD": "mock-credential-1"}


def test_L2_10_a_failed_request_never_puts_the_session_cookie_into_the_exception_text(tmp_path):
    state = tmp_path / "s.json"
    state.write_text(json.dumps({"cookies": [{"name": "mybbuser", "value": "SECRETCOOKIE123", "domain": "127.0.0.1", "path": "/", "expires": -1,
                                              "httpOnly": False, "secure": False, "sameSite": "Lax"}], "origins": []}))
    for method, data in (("POST", {"username": "u", "password": "SECRETPASS456"}), ("GET", None)):
        with pytest.raises(Exception) as exc:
            fetch.fetch_page("http://127.0.0.1:9/member.php", method=method, data=data, session_path=str(state), pace=False, data_dir=tmp_path)
        text = str(exc.value) + repr(exc.value)
        assert "SECRETCOOKIE123" not in text and "SECRETPASS456" not in text and "Call log" not in text


def test_L2_10_the_sanitiser_removes_header_like_pairs():
    class E(Exception):
        pass
    out = fetch._safe_error_text(E("failed cookie: mybbuser=abc123 more\nCall log:\n  cookie: x=y"))
    assert "abc123" not in out and "Call log" not in out


def test_L4_12_the_background_monitor_writes_cycle_lines_into_monitor_log(tmp_path, mock):
    env = dict(os.environ, ACCEPT_DELAY_SCALE="0", SESSION_STORAGE_PATH=str(tmp_path / "s.json"), **MOCK_CRED)
    cmd = [sys.executable, "tools/run_monitor.py", "--db", str(tmp_path / "m.db"), "--data-dir", str(tmp_path), "--session-path", str(tmp_path / "s.json"),
           "--interval", "1", "--first-delay-max", "0", "--notify-file", str(tmp_path / "alerts.txt"), "--no-analysis"]
    started = subprocess.run(cmd + ["--start", "--background"], cwd=config.ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert started.returncode == 0, started.stdout + started.stderr
    log = tmp_path / "logs" / "monitor.log"
    try:
        deadline = time.time() + 40
        while time.time() < deadline and "cycle ok" not in (log.read_text() if log.exists() else ""):
            time.sleep(0.3)
        text = log.read_text()
        assert "monitor started" in text and "cycle ok" in text
    finally:
        subprocess.run(cmd + ["--stop"], cwd=config.ROOT, env=env, capture_output=True, text=True, timeout=90)
    assert not scheduler.lock_held(tmp_path)
    assert "monitor ended" in log.read_text()
