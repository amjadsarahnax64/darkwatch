"""ONE command to try the Live Monitor safely: a local mock forum + the real monitor on the SYNTHETIC demo database.

  bash tools/demo_monitor.sh               # terminal 1: starts the mock forum (127.0.0.1:8765) and the monitor, stays in front; Ctrl-C ends all
  bash tools/demo_monitor.sh monitor ...   # terminal 2: the same tools/run_monitor.py with the demo arguments, e.g.  monitor --status

Nothing here touches the real site, Discord (alerts go to data/demo/alerts.txt), the LLM proxy, ports 8080/8081 or the real database.
The demo folder data/demo/ is the monitor's data dir, so its flags are data/demo/KILL_LIVE.flag etc.
"""
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, scheduler  # noqa: E402

DEMO_DIR = Path(os.environ.get("DARKWATCH_DEMO_DIR") or config.ROOT / "data" / "demo")  # env overrides: tests only
PORT = int(os.environ.get("DARKWATCH_DEMO_PORT") or config.MOCK_PORT)
DB = DEMO_DIR / "demo.db"
USER, CRED = "mockuser", "mock-credential-1"  # the mock's own made-up login, not a real credential
SH = "bash tools/demo_monitor.sh monitor"


def monitor_args():
    return ["--db", str(DB), "--data-dir", str(DEMO_DIR), "--session-path", str(DEMO_DIR / "session.json"), "--base-url", f"http://127.0.0.1:{PORT}",
            "--interval", "20", "--first-delay-max", "2", "--notify-file", str(DEMO_DIR / "alerts.txt"), "--no-analysis"]


def demo_env():
    return dict(os.environ, SITE_USERNAME=USER, SITE_PASSWORD=CRED, SESSION_STORAGE_PATH=str(DEMO_DIR / "session.json"), ACCEPT_DELAY_SCALE="0.1")


def run_monitor(extra):
    return subprocess.run([sys.executable, str(config.ROOT / "tools" / "run_monitor.py"), *monitor_args(), *extra], cwd=config.ROOT, env=demo_env()).returncode


INSTRUCTIONS = f"""
================ DarkWatch monitor DEMO (mock forum + synthetic database; no real site, no Discord, no 8080/8081) ================
Open a SECOND terminal in {config.ROOT} and try, in this order:

 1. status                 {SH} --status
 2. kill flag              touch {DEMO_DIR}/KILL_LIVE.flag      -> the monitor stops by itself within seconds (see status: stop reason)
                           rm {DEMO_DIR}/KILL_LIVE.flag         -> then start again (step 5)
 3. hard kill + resume     kill -9 <pid shown by --status>        (then step 5: it resumes, no duplicates, no stale-lock problem)
 4. second start refused   {SH} --start        (while one is running)  -> "REFUSED: a monitor is already running"
 5. start again            {SH} --start --background
 6. stop                   {SH} --stop
 Duplicates check:         sqlite3 {DB} "select count(*), count(distinct source_post_id) from raw_leaks"   (the two numbers must be equal)
 Alerts (instead of Discord): cat {DEMO_DIR}/alerts.txt
Every ~45 s the mock forum publishes 2 new threads, so each monitor cycle (every ~20 s) has something to do.  Ctrl-C here ends everything.
=====================================================================================================================================
"""


def main(argv):
    if argv and argv[0] == "monitor":
        return run_monitor(argv[1:])
    from tests.mock_forum.server import MockServer
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    if not DB.is_file():
        subprocess.run([sys.executable, str(config.ROOT / "tools" / "make_demo_db.py"), "--out", str(DB)], check=True, cwd=config.ROOT)
    if scheduler.lock_held(DEMO_DIR):
        print("a demo monitor is already running; stop it first:", f"{SH} --stop")
        return 2
    for stale in list(DEMO_DIR.glob("KILL_*.flag")) + [DEMO_DIR / "BLOCKED.flag"]:
        if stale.exists():
            stale.unlink()  # only inside the demo folder: leftovers of a previous demo
            print("removed a leftover demo flag:", stale.name)
    try:
        mock = MockServer(USER, CRED, port=PORT).start()
    except OSError as exc:
        print(f"cannot bind the mock forum on 127.0.0.1:{PORT}: {exc}")
        return 2
    mock.reset()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # keep this terminal readable
    stop = threading.Event()

    def grow():
        while not stop.wait(45):
            mock.state["offset"] = min(mock.state.get("offset", 0) + 2, 40)
    threading.Thread(target=grow, daemon=True).start()
    print(f"mock forum up on {mock.base_url} (the monitor is told to use only this address)")
    code = run_monitor(["--start", "--background"])
    if code:
        mock.stop()
        return code
    print(INSTRUCTIONS)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        while not stop.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    print("\nstopping the demo ...")
    run_monitor(["--stop"])
    mock.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
