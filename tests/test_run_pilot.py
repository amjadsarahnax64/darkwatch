"""tools/run_pilot.py (D-061, P13-C): the one safe pilot entry. Tested ONLY against the local mock / with a fake runner; it never opens the gate itself."""
import sqlite3

import pytest
import requests

from core import config, site_guard
from tests.test_monitor import MOCK_CRED
from tools import run_pilot


class Fake:
    def __init__(self, out="monitor ended: finished: pilot complete\n", code=0, boom=False):
        self.out, self.code, self.boom, self.cmds = out, code, boom, []

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        if self.boom:
            raise KeyboardInterrupt
        return type("P", (), {"stdout": self.out, "stderr": "", "returncode": self.code})()


REAL = "https://forum.example.invalid"


def args(tmp_path, *extra):
    return ["--data-dir", str(tmp_path), "--db", str(tmp_path / "d.db"), "--base-url", REAL, *extra]


def test_real_mode_refuses_when_the_gate_is_closed_and_never_opens_it(tmp_path, capsys):
    fake = Fake()
    assert run_pilot.main(args(tmp_path), runner=fake) == 2
    assert not fake.cmds and not site_guard.gate_open(tmp_path) and not (tmp_path / site_guard.DONE_FLAG).exists()
    assert "gate is not open" in capsys.readouterr().out


def test_real_mode_refuses_an_expired_gate(tmp_path, monkeypatch):
    import time
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 7 * 3600)
    fake = Fake()
    assert run_pilot.main(args(tmp_path), runner=fake) == 2 and not fake.cmds


@pytest.mark.parametrize("flag", ["BLOCKED.flag", "KILL_LIVE.flag", site_guard.DONE_FLAG])
def test_any_stop_flag_or_a_finished_pilot_refuses(tmp_path, flag):
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    (tmp_path / flag).write_text("x")
    fake = Fake()
    assert run_pilot.main(args(tmp_path), runner=fake) == 2 and not fake.cmds


def test_a_used_pilot_counter_refuses(tmp_path):
    from core import request_budget
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    request_budget.bump_total(tmp_path, "pilot")
    fake = Fake()
    assert run_pilot.main(args(tmp_path), runner=fake) == 2 and not fake.cmds


def test_rehearsal_refuses_a_real_base_url_and_real_mode_refuses_a_loopback_one(tmp_path):
    fake = Fake()
    assert run_pilot.main(args(tmp_path, "--rehearsal"), runner=fake) == 2
    assert run_pilot.main(["--data-dir", str(tmp_path), "--db", str(tmp_path / "d.db"), "--base-url", "http://127.0.0.1:8765"], runner=fake) == 2
    assert not fake.cmds


def test_gate_is_closed_and_pilot_done_written_after_a_normal_end(tmp_path, capsys):
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    fake = Fake()
    code = run_pilot.main(["--rehearsal", "--data-dir", str(tmp_path), "--db", str(tmp_path / "d.db"), "--base-url", "http://127.0.0.1:8765"], runner=fake)
    assert code == 0 and (tmp_path / site_guard.DONE_FLAG).exists() and not site_guard.gate_open(tmp_path)
    cmd = fake.cmds[0]
    assert "--pilot" in cmd and "--with-replies" not in cmd and "--with-backfill" not in cmd
    out = capsys.readouterr().out
    assert "تسريبات انقرأت" in out and "مقفلة" in out


def test_gate_is_closed_on_every_abnormal_exit(tmp_path, capsys):
    for kw in ({"code": 3, "out": "monitor ended: stopped: block detected\n"}, {"boom": True}):
        d = tmp_path / str(len(kw))
        d.mkdir()
        site_guard.write_signed_flag(d, site_guard.GATE_FLAG)
        try:
            code = run_pilot.main(["--rehearsal", "--data-dir", str(d), "--db", str(d / "d.db"), "--base-url", "http://127.0.0.1:8765"], runner=Fake(**kw))
        except KeyboardInterrupt:
            code = None
        assert (d / site_guard.DONE_FLAG).exists() and not site_guard.gate_open(d)
        assert code in (1, None)
    assert "غير عادية" in capsys.readouterr().out


def test_real_mode_always_writes_pilot_done_even_if_the_gate_expired_mid_run(tmp_path, monkeypatch):
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    (tmp_path / "capture_request_count.txt").write_text("6")
    from tools import backfill_real_site_ledger
    backfill_real_site_ledger.main(["--data-dir", str(tmp_path)])             # real mode needs the ledger
    monkeypatch.setattr(run_pilot.preflight_window, "run_checks", lambda *a: [])
    fake = Fake()
    run_pilot.main(args(tmp_path), runner=fake)
    assert (tmp_path / site_guard.DONE_FLAG).exists()


def test_the_pilot_never_enables_replies_or_images(tmp_path):
    src = open(run_pilot.__file__).read()
    assert "--with-replies" not in src.split("cmd = [")[1].split("]")[0]
    assert "open_gate(" not in src and "write_signed_flag" not in src


def test_rehearsal_on_the_mock_reads_at_most_three_leaks_and_closes_the_gate(tmp_path, mock, monkeypatch):
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "offset": 0, "total_pages": 50}, timeout=5)
    for k, v in {"ACCEPT_DELAY_SCALE": "0", "SESSION_STORAGE_PATH": str(tmp_path / "s.json"), **MOCK_CRED}.items():
        monkeypatch.setenv(k, v)
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    try:
        code = run_pilot.main(["--rehearsal", "--data-dir", str(tmp_path), "--db", str(tmp_path / "pm.db"), "--base-url", mock.base_url, "--no-analysis", "--notify-file",
                               str(tmp_path / "alerts.txt"), "--interval", "1", "--first-delay-max", "0", "--session-path", str(tmp_path / "s.json")])
        assert code == 0
        c = sqlite3.connect(tmp_path / "pm.db")
        assert c.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == config.PILOT_MAX_LEAKS
        c.close()
        assert (tmp_path / site_guard.DONE_FLAG).exists() and not site_guard.gate_open(tmp_path)
        gets = [e for e in requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"] if e[0] == "GET"]
        assert len(gets) <= config.PILOT_MAX_REQUESTS and not [e for e in gets if "page=2" in e[1]]
    finally:
        requests.post(mock.base_url + "/__mock/control", json={"offset": 0, "mode": "normal", "total_pages": 3}, timeout=5)


def test_audit_M1_sigterm_still_closes_the_gate(tmp_path):
    import os
    import signal
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)

    def killed(cmd, **kw):
        os.kill(os.getpid(), signal.SIGTERM)

    assert run_pilot.main(["--rehearsal", "--data-dir", str(tmp_path), "--db", str(tmp_path / "d.db"), "--base-url", "http://127.0.0.1:8765"], runner=killed) == 1
    assert (tmp_path / site_guard.DONE_FLAG).exists() and not site_guard.gate_open(tmp_path)
    assert signal.getsignal(signal.SIGTERM) in (signal.SIG_DFL, signal.default_int_handler) or callable(signal.getsignal(signal.SIGTERM))


def test_audit_M2_one_failing_close_step_never_leaves_the_other_flag_open(tmp_path, monkeypatch):
    from pathlib import Path
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    site_guard.write_signed_flag(tmp_path, site_guard.REPLY_ON_FLAG)
    real = Path.write_text

    def boom(self, *a, **k):
        if self.name == site_guard.DONE_FLAG:
            raise OSError(28, "disk full")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "write_text", boom)
    with pytest.raises(OSError):
        site_guard.close_gate(tmp_path)
    assert not site_guard.gate_open(tmp_path) and not site_guard.reply_switch_on(tmp_path)


def test_audit_LOW_rehearsal_refuses_while_the_real_gate_is_open_in_the_real_data_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    fake = Fake()
    assert run_pilot.main(["--rehearsal", "--db", str(tmp_path / "d.db"), "--base-url", "http://127.0.0.1:8765"], runner=fake) == 2 and not fake.cmds
    assert site_guard.gate_open(tmp_path)
