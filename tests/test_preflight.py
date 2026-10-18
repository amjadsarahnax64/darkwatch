"""P12-A: the pre-flight tool is offline, read-only and never prints .env values."""
import socket
import subprocess
import sys

from core import config, db
from tools import preflight_window


def test_preflight_reports_flags_and_never_touches_the_network(tmp_path, monkeypatch):
    db.init_db(tmp_path / "d.db")
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used")))
    levels = dict((t, l) for l, t in preflight_window.run_checks(tmp_path / "d.db", tmp_path))
    assert levels["no BLOCKED.flag / KILL_*.flag"] == "OK"
    (tmp_path / "KILL_LIVE.flag").write_text("")
    assert [l for l, t in preflight_window.run_checks(tmp_path / "d.db", tmp_path) if t.startswith("stop flag")] == ["FAIL"]


def test_preflight_exit_code_and_no_secret_values(tmp_path):
    (tmp_path / "BLOCKED.flag").write_text("")
    r = subprocess.run([sys.executable, "tools/preflight_window.py", "--db", str(tmp_path / "x.db")], cwd=config.ROOT, capture_output=True, text=True)
    assert r.returncode == 1 and "NOT READY" in r.stdout
    env_file = config.ROOT / ".env"
    if env_file.is_file():
        from dotenv import dotenv_values
        for name in ("SITE_USERNAME", "SITE_PASSWORD", "DISCORD_WEBHOOK_URL"):
            v = (dotenv_values(env_file).get(name) or "").strip()
            assert not v or v not in r.stdout + r.stderr
