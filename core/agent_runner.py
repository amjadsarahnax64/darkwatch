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

from core import block_detector, config, db, model_relay, site_guard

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
    root = db._agents_dir() / "image_agent"
    try:
        return ("DARKWATCH_VISION_STRICT" in (root / "agent.py").read_text(encoding="utf-8")
                and "DARKWATCH_VISION_ALLOW" in (root / "core" / "llm_client.py").read_text(encoding="utf-8")
                and "parse_read_confidence" in (root / "core" / "vision_steps.py").read_text(encoding="utf-8"))
    except OSError:
        return False


def local_only_installed():
    """True when the agent carries patch 3 (local-only mode + purpose preamble). Source text only."""
    root = db._agents_dir() / "image_agent"
    try:
        return ("DARKWATCH_VISION_LOCAL_ONLY" in (root / "agent.py").read_text(encoding="utf-8")
                and "PURPOSE_PREAMBLE" in (root / "core" / "vision_steps.py").read_text(encoding="utf-8"))
    except OSError:
        return False


def worker_env(data_dir=None, *, external_vision=False, allow_tier2=False, strict_vision=False, local_only=False):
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
    if local_only:  # empty allow-list: NO model may see the image; Tesseract + deterministic cues only (agent patch 3)
        env.update({"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_VISION_LOCAL_ONLY": "1", "DARKWATCH_EXTERNAL_VISION": "0"})
        for k in ("DARKWATCH_VISION_ALLOW", "DARKWATCH_PRIMARY_VISION_CHAIN", "DARKWATCH_PRIMARY_BASE_URL"):
            env.pop(k, None)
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
    """Number of images the worker could pick up (status NULL or a stale in_progress) that are NOT provably loopback: a leak that does not
    exist, a non-numeric / unicode-digit leak id, a NULL or non-loopback thread URL all count as REAL. A database error counts as 'real' too
    (fail closed). A missing database file has nothing to process."""
    import sqlite3
    path = Path(db_path)
    if not path.is_file():
        return 0
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            rows = conn.execute("SELECT i.leak_id, COALESCE(l.raw_url, e.raw_url) FROM leak_images i "
                                "LEFT JOIN leaks l ON l.id = CASE WHEN i.leak_id GLOB '[0-9]*' AND i.leak_id NOT GLOB '*[^0-9]*' THEN CAST(i.leak_id AS INTEGER) END "
                                "LEFT JOIN leaks e ON e.external_id = i.leak_id AND l.id IS NULL "          # a leak id that is the leak's external id (synthetic rows)
                                "WHERE i.status IS NULL OR i.status = 'in_progress'").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return 1
    return sum(1 for (_lid, url) in rows if not url or not site_guard.is_loopback_host(urlparse(url).hostname))


def leak_is_real(conn, leak_id):
    """Same rule as real_images_pending for ONE image row: not provably loopback (unknown leak, odd id, NULL / non-loopback url) = real."""
    row = conn.execute("SELECT COALESCE(l.raw_url, e.raw_url) FROM (SELECT ? AS lid) i "
                       "LEFT JOIN leaks l ON l.id = CASE WHEN i.lid GLOB '[0-9]*' AND i.lid NOT GLOB '*[^0-9]*' THEN CAST(i.lid AS INTEGER) END "
                       "LEFT JOIN leaks e ON e.external_id = i.lid AND l.id IS NULL", (str(leak_id),)).fetchone()
    url = row[0] if row else None
    return not url or not site_guard.is_loopback_host(urlparse(url).hostname)


def vision_models_all_cooling(data_dir=None, now=None):
    """True when EVERY allow-listed vision model is inside a cooldown in the image agent's own health DB: a worker run would claim rows (the agent counts an attempt at claim time)
    and make no model call at all, so the run is skipped instead (D-066: an attempt is not spent when no model call can be made). Read-only; unreadable = False (run)."""
    import sqlite3
    names = config.vision_allowlist()
    path = Path(data_dir or config.DATA_DIR) / "agents_model_health.db"
    if not names or not path.is_file():
        return False
    now = time.time() if now is None else now
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        try:
            rows = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT model, status, cooldown_until FROM model_health")}
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return all(n in rows and rows[n][0] == "unhealthy" and float(rows[n][1] or 0) > now for n in names)


def _vision_proxy_ok():
    host_ok = site_guard.is_loopback_host(urlparse(config.VISION_PROXY_URL).hostname)
    try:
        port = urlparse(config.VISION_PROXY_URL).port
    except ValueError:
        return False
    return host_ok and port not in (8080, 8081, config.DASHBOARD_PORT)       # never the NVIDIA proxy (text allow-list only) nor the dead proxy; the aggregator is the vision route


def _guard_real_images(agent, db_path, args, data_dir):
    """Returns None (no real images), "strict" (real-leak images pending: allow-listed models only) or "local_only" (the allow-list is EMPTY: no model at
    all). EVERY invocation except exactly --stats / --requeue-retryable is guarded (the worker defaults to --once when no mode is given)."""
    if agent != "image" or (args and args[0] in ("--stats", "--requeue-retryable") and not {"--once", "--loop"} & set(args)) or not real_images_pending(db_path):
        return None
    if not site_guard.gate_open(data_dir):
        raise RealImagesRefused("real-leak images are pending and the pilot gate is closed: the image worker is not started")
    if not config.vision_allowlist():
        if not local_only_installed():
            raise RealImagesRefused("real-leak images are pending, the vision allow-list is EMPTY and the agent lacks the local-only mode (agent_patches/image_vision_policy3.patch): not started")
        return "local_only"
    if not _vision_proxy_ok():
        raise RealImagesRefused("the vision proxy URL is not a loopback address or is 8080/8081: real-leak images are not sent there")
    if not vision_policy_installed():
        raise RealImagesRefused("real-leak images are pending but the agent does not carry the vision policy patch (agent_patches/image_vision_policy.patch): not started")
    return "strict"


def run_worker(agent, db_path, *, args=("--once",), data_dir=None, timeout=None, external_vision=False, allow_tier2=False, runner=subprocess.run,
               force_local_only=False):
    """One worker invocation (blocking). Raises Blocked/Kill errors BEFORE starting if a stop flag exists.
    force_local_only (core/image_fallback.py only): the image worker runs WITHOUT any model (Tesseract + cues) on a scratch database; the caller has already
    checked the gate for the real rows. Needs agent patch 3."""
    block_detector.guard_all_flags(data_dir)
    if force_local_only:
        if agent != "image" or not local_only_installed():
            raise RealImagesRefused("the local-only mode needs the image agent with agent_patches/image_vision_policy3.patch")
        strict = "local_only"
    else:
        strict = _guard_real_images(agent, db_path, args, data_dir)
    root = agent_root(agent)
    if agent == "image" and strict == "strict" and not (args and args[0] in ("--stats", "--requeue-retryable")) and vision_models_all_cooling(data_dir):
        return WorkerResult(agent, 0, [], {"type": "summary", "agent": "image_agent", "skipped": "all_vision_models_cooling", "claimed": 0, "processed": 0, "written": 0, "success": 0, "failed": 0}, "")
    cmd = [worker_python(), "tools/worker.py", "--db", str(db_path), *args]
    wrapper = os.environ.get("DARKWATCH_LINK_WRAPPER", "").strip() if agent == "link" else ""
    if wrapper and site_guard.gate_open(data_dir):     # an operator wrapper (sandbox / test fakes) is never allowed while the pilot gate is open (audit M5)
        raise AgentRunnerError("DARKWATCH_LINK_WRAPPER is set while the pilot gate is open: unset it (it could replace the real Tier2 providers)")
    if wrapper:                                  # e.g. `unshare -rn` (no network at all) or tools/link_sandbox.py: a command PREFIX for the link worker only
        import shlex
        cmd = [*shlex.split(wrapper), *cmd]
    env = worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2, strict_vision=(strict == "strict"), local_only=(strict == "local_only"))
    if runner is subprocess.run and agent == "image" and strict != "local_only":
        # D-066: the image agent's own model calls go through a local ledgering relay when (and only when) the target is the real 8080 / 8082: every call is in data/model_calls.jsonl, capped
        with model_relay.Relays(env.get("DARKWATCH_LLM_BASE_URL"), env.get("DARKWATCH_PRIMARY_BASE_URL"), data_dir) as relays:
            if env.get("DARKWATCH_LLM_BASE_URL"):
                env["DARKWATCH_LLM_BASE_URL"] = relays.text_url
            if env.get("DARKWATCH_PRIMARY_BASE_URL"):
                env["DARKWATCH_PRIMARY_BASE_URL"] = relays.vision_url
            proc = runner(cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=timeout)
    else:
        proc = runner(cmd, cwd=str(root), env=env, capture_output=True, text=True, timeout=timeout)
    items, summary = _parse(proc.stdout)
    return WorkerResult(agent, proc.returncode, items, summary, (proc.stderr or "")[-400:])


def stats(agent, db_path, **kw):
    return run_worker(agent, db_path, args=("--stats",), **kw)


def requeue_spacing_s():
    raw = os.environ.get("DARKWATCH_REQUEUE_SPACING_S")
    try:
        return float(raw) if raw not in (None, "") else float(config.IMAGE_REQUEUE_MIN_SPACING_S)
    except ValueError:
        return float(config.IMAGE_REQUEUE_MIN_SPACING_S)


def requeue_retryable(agent, db_path, max_attempts=3, **kw):
    """Maintenance step (never in a tight loop): retryable rows with attempts < max_attempts go back to the queue. For the IMAGE agent two requeues must be at least
    IMAGE_REQUEUE_MIN_SPACING_S (200 s, longer than the longest 180 s model cooldown) apart: a sooner call is skipped and says how long to wait (state in data/requeue_state.json)."""
    if agent == "image":
        import json
        state_dir = Path(kw.get("data_dir") or config.DATA_DIR)
        state = state_dir / "requeue_state.json"
        spacing = requeue_spacing_s()
        try:
            last = float(json.loads(state.read_text()).get("image_last_requeue", 0))
        except (OSError, ValueError, AttributeError):
            last = 0.0
        wait = spacing - (time.time() - last)
        if wait > 0:
            return WorkerResult(agent, 0, [], {"type": "requeue", "requeued": 0, "skipped": "spacing", "wait_s": round(wait, 1)}, "")
        state_dir.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"image_last_requeue": time.time()}))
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
    if agent == "image":      # the guard (gate, flags, allow-list) is evaluated once per start: a loop would keep running after a gate expiry / new real images (audit H1)
        raise AgentRunnerError("the image worker never runs as a loop: call run_worker(--once) repeatedly, it re-checks the gate and the flags every time")
    strict = _guard_real_images(agent, db_path, ("--loop",), data_dir)
    root = agent_root(agent)
    log_dir = Path(data_dir) if data_dir else config.DATA_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    out = open(log_dir / f"agent_{agent}_worker.log", "ab")  # a file, not a pipe: nobody has to drain it, the worker never blocks on a full pipe
    try:
        return subprocess.Popen([worker_python(), "tools/worker.py", "--db", str(db_path), "--loop", "--sleep", str(sleep)], cwd=str(root),
                                env=worker_env(data_dir, external_vision=external_vision, allow_tier2=allow_tier2, strict_vision=(strict == "strict"), local_only=(strict == "local_only")), stdout=out,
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
