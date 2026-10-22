"""Run ImageAgent / LinkAgent ONLY as separate OS processes (`tools/worker.py` of each agent, CONTRACTS C2). Never imported, never threads.

* The agent code is read-only and is NOT copied: the root comes from DARKWATCH_AGENTS_DIR / ../agents (core.db._agents_dir).
* The worker gets a CLEAN environment (whitelist): no keys of ours, no .env values. LinkAgent Tier2 provider keys are passed only when
  the caller explicitly asks (allow_tier2=True); ImageAgent's external vision is OFF (DARKWATCH_EXTERNAL_VISION=0) unless the pilot gate
  is open AND the caller asks for it. PYTHONDONTWRITEBYTECODE=1 and a model-health DB in our data dir: nothing is written inside agents/.
* Exit codes (C2): 0 ok, 1 internal error / a worker process died, 2 bad arguments (our bug), 3 DB unreachable. The last stdout line is the
  JSON summary. Operational alerts are written to the alerts table (alert_type script_stopped, message prefixed with the kind).
* Stopping a loop worker: SIGTERM, a grace period longer than one item, SIGKILL only if it is still alive after the grace period.
"""
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from core import block_detector, config, db, site_guard

AGENT_DIRS = {"image": "image_agent", "link": "link_agent"}
STOP_GRACE_SECONDS = 150  # longer than one item (~25 s per image, up to ~2 min with OCR fallback)
TIER2_KEYS = ("DARKWATCH_URLSCAN_API_KEY", "DARKWATCH_HYBRID_ANALYSIS_API_KEY", "DARKWATCH_URLSCAN_BASE_URL", "DARKWATCH_HYBRID_ANALYSIS_BASE_URL")


class AgentRunnerError(RuntimeError):
    """Our side of the integration is wrong (bad arguments, missing agent dir)."""


@dataclass
class WorkerResult:
    agent: str
    exit_code: int
    items: list = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    stderr_tail: str = ""


def worker_python():
    return os.environ.get("DARKWATCH_AGENT_PYTHON") or sys.executable


def agent_root(agent):
    if agent not in AGENT_DIRS:
        raise AgentRunnerError(f"unknown agent {agent!r}")
    root = db._agents_dir() / AGENT_DIRS[agent]
    if not (root / "tools" / "worker.py").is_file():
        raise AgentRunnerError(f"{root}/tools/worker.py not found")
    return root


def vision_policy_installed():
    """True when the agent carries the image vision policy patch (agent_patches/image_vision_policy.patch applied by the owner). Looks at the
    agent's source TEXT only (never imports it)."""
    try:
        return "DARKWATCH_VISION_STRICT" in (db._agents_dir() / "image_agent" / "agent.py").read_text(encoding="utf-8")
    except OSError:
        return False


def worker_env(data_dir=None, *, external_vision=False, allow_tier2=False, strict_vision=False):
    data_dir = Path(data_dir) if data_dir else config.DATA_DIR
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TESSDATA_PREFIX") if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["DARKWATCH_MODEL_HEALTH_DB"] = str(data_dir / "agents_model_health.db")
    env["DARKWATCH_LLM_BASE_URL"] = config.LLM_PROXY_URL
    vision_allowed = bool(external_vision and site_guard.gate_open(data_dir))
    env["DARKWATCH_EXTERNAL_VISION"] = "1" if vision_allowed else "0"
    if strict_vision:  # REAL leak images (D-059): strict agent mode + allow-lists of RETURNED names, nothing outside them is ever used
        names = ",".join(config.vision_allowlist())
        env.update({"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_VISION_ALLOW": names, "DARKWATCH_PRIMARY_VISION_CHAIN": ",".join(config.vision_chain()),
                    "DARKWATCH_PRIMARY_BASE_URL": config.VISION_PROXY_URL,
                    "DARKWATCH_TEXT_CHAIN": ",".join(config.llm_sensitive_allowlist()), "DARKWATCH_TEXT_ALLOW": ",".join(config.llm_sensitive_allowlist())})
    if allow_tier2:
        env.update({k: os.environ[k] for k in TIER2_KEYS if k in os.environ})
    return env


def _parse(stdout):
    items, summary = [], {}
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "item":
            items.append(obj)
        elif isinstance(obj, dict) and obj.get("type") in ("summary", "stats", "requeue"):
            summary = obj
    return items, summary


class RealImagesRefused(AgentRunnerError):
    """Images of REAL leaks are pending but the pilot gate is closed: the image worker is not started (the agent's fallback would send every
    image to the regular proxy 8080 even with DARKWATCH_EXTERNAL_VISION=0, measured in tools/image_agent_e2e.py)."""


def real_images_pending(db_path):
    """Number of unanalysed images that belong to a leak whose thread URL is not on loopback."""
    import sqlite3
    path = Path(db_path)
    if not path.is_file():
        return 0
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        rows = conn.execute("SELECT DISTINCT l.raw_url FROM leak_images i JOIN leaks l ON l.id = CAST(i.leak_id AS INTEGER) WHERE i.status IS NULL").fetchall()
        return sum(1 for (url,) in rows if url and not site_guard.is_loopback_host(urlparse(url).hostname))
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def _guard_real_images(agent, db_path, args, data_dir):
    """Returns True when the worker must run in STRICT vision mode (real-leak images pending)."""
    if not (agent == "image" and ("--once" in args or "--loop" in args)) or not real_images_pending(db_path):
        return False
    if not site_guard.gate_open(data_dir):
        raise RealImagesRefused("real-leak images are pending and the pilot gate is closed: the image worker is not started")
    if not config.vision_allowlist():
        raise RealImagesRefused("real-leak images are pending but the vision allow-list is EMPTY (the owner records it as D-060): not started")
    if not vision_policy_installed():
        raise RealImagesRefused("real-leak images are pending but the agent does not carry the vision policy patch (agent_patches/image_vision_policy.patch): not started")
    return True


def run_worker(agent, db_path, *, args=("--once",), data_dir=None, timeout=None, external_vision=False, allow_tier2=False, runner=subprocess.run):
    """One worker invocation (blocking). Raises Blocked/Kill errors BEFORE starting if a stop flag exists."""
    block_detector.guard_all_flags(data_dir)
    strict = _guard_real_images(agent, db_path, args, data_dir)
    root = agent_root(agent)
    cmd = [worker_python(), "tools/worker.py", "--db", str(db_path), *args]
    proc = runner(cmd, cwd=str(root), env=worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2, strict_vision=strict), capture_output=True, text=True,
                  timeout=timeout)
    items, summary = _parse(proc.stdout)
    return WorkerResult(agent, proc.returncode, items, summary, (proc.stderr or "")[-400:])


def stats(agent, db_path, **kw):
    return run_worker(agent, db_path, args=("--stats",), **kw)


def requeue_retryable(agent, db_path, max_attempts=3, **kw):
    """Maintenance step (never in a tight loop): retryable rows with attempts < max_attempts go back to the queue."""
    return run_worker(agent, db_path, args=("--requeue-retryable", "--max-attempts", str(max_attempts)), **kw)


def _alert(conn, severity, message):
    with conn:
        conn.execute("INSERT INTO alerts (alert_type, severity, message, created_at) VALUES ('script_stopped', ?, ?, ?)",
                     (severity, message[:300], datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")))


def handle_result(conn, result):
    """Turn a worker result into operational alerts (P11.M1): exit 1/3 and write_errors are critical, parked rows are normal.
    Returns the list of alert kinds raised. Exit 2 is OUR bug: raised, never hidden."""
    kinds = []
    if result.exit_code == 2:
        raise AgentRunnerError(f"{result.agent} worker rejected our arguments: {result.stderr_tail}")
    if result.exit_code in (1, 3):
        _alert(conn, "critical", f"agent_worker_exit: {result.agent} worker exited with {result.exit_code} ({result.stderr_tail[-120:]})")
        kinds.append("agent_worker_exit")
    elif result.exit_code != 0:
        _alert(conn, "critical", f"agent_worker_exit: {result.agent} worker exited with unexpected code {result.exit_code}")
        kinds.append("agent_worker_exit")
    if int(result.summary.get("write_errors") or 0) > 0:
        _alert(conn, "critical", f"agent_write_errors: {result.agent} worker had {result.summary['write_errors']} write errors")
        kinds.append("agent_write_errors")
    if int(result.summary.get("parked") or 0) > 0:
        _alert(conn, "normal", f"agent_parked_rows: {result.agent} has {result.summary['parked']} parked rows (max attempts reached): manual attention")
        kinds.append("agent_parked_rows")
    return kinds


def start_loop(agent, db_path, *, data_dir=None, sleep=30, external_vision=False, allow_tier2=False):
    """Start a --loop worker as a child process (own session). Stop it with stop_loop()."""
    block_detector.guard_all_flags(data_dir)
    strict = _guard_real_images(agent, db_path, ("--loop",), data_dir)
    root = agent_root(agent)
    log_dir = Path(data_dir) if data_dir else config.DATA_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    out = open(log_dir / f"agent_{agent}_worker.log", "ab")  # a file, not a pipe: nobody has to drain it, the worker never blocks on a full pipe
    try:
        return subprocess.Popen([worker_python(), "tools/worker.py", "--db", str(db_path), "--loop", "--sleep", str(sleep)], cwd=str(root),
                                env=worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2, strict_vision=strict), stdout=out,
                                stderr=subprocess.STDOUT, start_new_session=True)
    finally:
        out.close()


def stop_loop(proc, grace=STOP_GRACE_SECONDS):
    """SIGTERM first (the item in flight finishes, unfinished rows go back to the queue); SIGKILL only after the grace period."""
    if proc.poll() is not None:
        return proc.returncode
    _signal_group(proc, signal.SIGTERM)  # the worker and the processes it forked (ImageAgent sanitizer / OCR children)
    deadline = time.time() + grace
    while time.time() < deadline:
        if proc.poll() is not None:
            return proc.returncode
        time.sleep(0.2)
    _signal_group(proc, signal.SIGKILL)
    proc.wait()
    return proc.returncode


def _signal_group(proc, sig):
    try:
        os.killpg(os.getpgid(proc.pid), sig)  # start_new_session=True made the worker its own group leader
    except (ProcessLookupError, PermissionError):
        try:
            proc.send_signal(sig)
        except ProcessLookupError:
            pass
