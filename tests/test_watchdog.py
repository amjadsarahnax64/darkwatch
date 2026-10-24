"""D-084: tools/watchdog.py - reads the monitor heartbeat, alerts (rate-limited) only when a gate is open and the monitor is silent. Includes a REAL monitor killed with kill -9."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest
import requests

from core import checkpoints, config, db, site_guard
from tools import watchdog


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "w.db"
    db.init_db(path)
    conn = db.connect(path)
    yield conn, tmp_path, str(path)
    conn.close()


def beat(conn, epoch):
    checkpoints.set(conn, "monitor_heartbeat", f"{epoch:.0f}")


def open_gate(d):
    site_guard.write_signed_flag(d, site_guard.SESSION_GATE_FLAG, {"session_id": "s1"})


def test_no_gate_means_no_alert_ever(env):
    conn, d, path = env
    beat(conn, time.time() - 99999)
    sent = []
    status, text, alerted = watchdog.run_once(d, path, notify=sent.append)
    assert status == "idle" and not alerted and sent == []


def test_a_fresh_heartbeat_is_ok_and_a_stale_one_alerts_once_per_cooldown(env):
    conn, d, path = env
    open_gate(d)
    beat(conn, time.time() + 1)                # a heartbeat written after the gate was opened
    assert watchdog.run_once(d, path)[0] == "ok"
    sent = []
    beat(conn, time.time() - 3600)
    now = time.time() + 700           # the gate is "older" than the 10 minute limit and so is the heartbeat
    status, text, alerted = watchdog.run_once(d, path, stale_minutes=10, notify=lambda m: sent.append(m) or True, now=now)
    assert status == "stale" and alerted and len(sent) == 1 and "monitor heartbeat lost" in sent[0] and "NOT held" in text
    again = watchdog.run_once(d, path, stale_minutes=10, notify=lambda m: sent.append(m) or True, now=now + 60)
    assert again[0] == "stale" and not again[2] and len(sent) == 1 and "suppressed" in again[1]          # rate-limited
    third = watchdog.run_once(d, path, stale_minutes=10, notify=lambda m: sent.append(m) or True, now=now + 16 * 60)
    assert third[2] and len(sent) == 2                                                                   # after the cooldown it alerts again
    lines = (d / "logs" / "watchdog.log").read_text().splitlines()
    assert len(lines) == 4 and "stale" in lines[1]


def test_a_gate_just_opened_with_no_monitor_yet_is_not_an_alarm(env):
    conn, d, path = env
    beat(conn, time.time() - 99999)           # an old heartbeat from a previous run
    open_gate(d)
    sent = []
    status, text, alerted = watchdog.run_once(d, path, stale_minutes=10, notify=sent.append)
    assert status == "waiting" and sent == []
    later = watchdog.run_once(d, path, stale_minutes=10, notify=lambda m: sent.append(m) or True, now=time.time() + 11 * 60)
    assert later[0] == "stale" and "no heartbeat at all since the gate was opened" in later[1] and len(sent) == 1


def test_dry_run_writes_nothing_and_sends_nothing(env):
    conn, d, path = env
    open_gate(d)
    sent = []
    status, text, alerted = watchdog.run_once(d, path, stale_minutes=1, dry_run=True, notify=sent.append, now=time.time() + 600)
    assert status == "stale" and "DRY RUN: would send a Discord alert" in text and not alerted and sent == []
    assert not (d / "logs").exists() and not (d / watchdog.STATE_NAME).exists()


def test_a_failed_delivery_is_reported_and_still_rate_limited(env):
    conn, d, path = env
    open_gate(d)
    status, text, alerted = watchdog.run_once(d, path, stale_minutes=1, notify=lambda m: False, now=time.time() + 600)
    assert status == "stale" and not alerted and "NOT delivered" in text


def test_cli_once_exit_codes(env, capsys):
    conn, d, path = env
    assert watchdog.main(["--db", path, "--once", "--dry-run"]) == 0 and "[idle]" in capsys.readouterr().out
    open_gate(d)
    assert watchdog.main(["--db", path, "--once", "--dry-run", "--stale-minutes", "0.0001"]) in (0, 1)


# ---- a real monitor on the mock, killed with kill -9
def test_a_killed_monitor_is_detected(tmp_path, mock):
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "offset": 0, "total_pages": 1}, timeout=5)
    open_gate(tmp_path)
    envv = dict(os.environ, ACCEPT_DELAY_SCALE="0", SESSION_STORAGE_PATH=str(tmp_path / "s.json"), SITE_USERNAME="mockuser", SITE_PASSWORD="mock-credential-1")
    dbp = str(tmp_path / "mon.db")
    proc = subprocess.Popen([sys.executable, "tools/run_monitor.py", "--start", "--db", dbp, "--data-dir", str(tmp_path), "--session-path", str(tmp_path / "s.json"), "--interval", "1",
                             "--first-delay-max", "0", "--no-analysis"], cwd=config.ROOT, env=envv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        end = time.time() + 60
        while time.time() < end and watchdog.heartbeat(dbp) is None:
            time.sleep(0.3)
        assert watchdog.heartbeat(dbp) is not None, "the monitor never wrote a heartbeat"
        status, text, _ = watchdog.run_once(tmp_path, dbp, stale_minutes=10, dry_run=True)
        assert status == "ok" and "lock held" in text
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=20)
        time.sleep(3.5)
        sent = []
        status, text, alerted = watchdog.run_once(tmp_path, dbp, stale_minutes=2 / 60, notify=lambda m: sent.append(m) or True)       # a 2 second limit (the heartbeat is stored in whole seconds)
        assert status == "stale" and alerted and "NOT held (process gone" in text and len(sent) == 1
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        requests.post(mock.base_url + "/__mock/control", json={"offset": 0, "mode": "normal", "total_pages": 3}, timeout=5)


def test_an_unwritable_cooldown_file_does_not_kill_the_watchdog(env):
    conn, d, path = env
    open_gate(d)
    (d / watchdog.STATE_NAME).mkdir()                    # writing the state file will fail
    sent = []
    status, text, alerted = watchdog.run_once(d, path, stale_minutes=1, notify=lambda m: sent.append(m) or True, now=time.time() + 600)
    assert status == "stale" and alerted and "could not write the cooldown file" in text
