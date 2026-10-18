"""The one-command monitor demo (tools/demo_monitor.sh): mock forum + monitor on a demo DB; kill flag, kill -9, double start, stop."""
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time

from core import config, scheduler


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_for(cond, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.2)
    return False


def test_demo_command_end_to_end(tmp_path):
    demo = tmp_path / "demo"
    env = dict(os.environ, DARKWATCH_DEMO_DIR=str(demo), DARKWATCH_DEMO_PORT=str(free_port()), DARKWATCH_DATA_DIR=str(tmp_path))
    front = subprocess.Popen([sys.executable, "tools/demo_monitor.py"], cwd=config.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    mon = lambda *a: subprocess.run([sys.executable, "tools/demo_monitor.py", "monitor", *a], cwd=config.ROOT, env=env, capture_output=True, text=True, timeout=90)
    db = demo / "demo.db"

    def counts():
        c = sqlite3.connect(db)
        try:
            return c.execute("SELECT COUNT(*), COUNT(DISTINCT source_post_id) FROM raw_leaks").fetchone()
        finally:
            c.close()

    def pid():
        return json.loads((demo / "monitor.pid").read_text())["pid"]
    try:
        assert wait_for(lambda: scheduler.lock_held(demo)), "monitor did not start"
        assert "running: YES" in mon("--status").stdout
        second = mon("--start")
        assert second.returncode == 2 and "REFUSED" in second.stdout  # a second --start is refused
        assert wait_for(lambda: counts()[0] > 5)
        (demo / "KILL_LIVE.flag").write_text("")  # kill flag: the monitor stops by itself
        assert wait_for(lambda: not scheduler.lock_held(demo), 60), "kill flag did not stop the monitor"
        assert "REFUSED" in mon("--start").stdout  # and it will not start while the flag exists
        (demo / "KILL_LIVE.flag").unlink()
        assert mon("--start", "--background").returncode == 0
        before = counts()[0]
        os.kill(pid(), signal.SIGKILL)  # kill -9, then restart: resumes, no duplicates, no stale-lock problem
        assert wait_for(lambda: not scheduler.lock_held(demo))
        assert mon("--start", "--background").returncode == 0 and scheduler.lock_held(demo)
        total, distinct = counts()
        assert total == distinct and total >= before
        assert mon("--stop").returncode == 0 and not scheduler.lock_held(demo)
        assert "REAL (non-loopback) host recorded by the site layer: 0" in mon("--status").stdout
    finally:
        front.send_signal(signal.SIGINT)
        try:
            front.wait(timeout=30)
        except subprocess.TimeoutExpired:
            front.kill()
        mon("--stop")
