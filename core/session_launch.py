"""D-102: a REAL supervised session may only be started by tools/run_session.py (it prints the plan and asks for the typed "yes"). run_session writes a launch record
(session id, random nonce, its own pid) and hands the nonce to the monitor through the environment; `tools/run_monitor.py --start --session <id>` against a real host refuses
unless the record, the nonce, the session id and the parent pid all match. This is an ACCIDENT guard (it stops a direct run_monitor call that skips the confirmation); it is not a
defence against someone who can already write files in data/ (they can forge the signed gate too)."""
import json
import os
import secrets
from pathlib import Path

LAUNCH_NAME = "SESSION_LAUNCH.json"
ENV_NAME = "DARKWATCH_SESSION_LAUNCH"


def _path(data_dir):
    return Path(data_dir) / LAUNCH_NAME


def write(data_dir, session_id):
    """Create the launch record (0600) and return the nonce to pass to the monitor as env DARKWATCH_SESSION_LAUNCH."""
    nonce = secrets.token_hex(16)
    path = _path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.unlink()                  # never write through a symlink / into an older file with a wider mode (audit L1)
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"session_id": session_id, "nonce": nonce, "pid": os.getpid()}, fh)
    return nonce


def verify(data_dir, session_id, env=None, ppid=None):
    """True only for a monitor started by run_session.py for THIS session (record + nonce + session id + parent pid)."""
    env = os.environ if env is None else env
    try:
        record = json.loads(_path(data_dir).read_text(encoding="utf-8"))
        return (isinstance(record, dict) and record.get("session_id") == session_id and bool(record.get("nonce"))
                and secrets.compare_digest(str(record["nonce"]), str(env.get(ENV_NAME, "")))
                and int(record.get("pid", -1)) == (os.getppid() if ppid is None else ppid))
    except (OSError, ValueError, TypeError):
        return False


def clear(data_dir):
    try:
        _path(data_dir).unlink()
    except OSError:
        pass
