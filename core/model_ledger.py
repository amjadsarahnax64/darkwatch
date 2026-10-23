"""Append-only ledger of EVERY real call to a model proxy (8080 text, 8082 vision): data/model_calls.jsonl. One `call` line is written BEFORE the request leaves
(the per-session cap is enforced from the ledger under a file lock), one `result` line after it. Rows hold: UTC time, session, port, purpose, requested model, returned model,
HTTP status, latency. NEVER a prompt, a response text, an image or a URL.

cap: DARKWATCH_MODEL_CALL_CAP (default 40) calls per PORT per SESSION; the session is DARKWATCH_SESSION_ID or, by default, the UTC date. Raised only by that owner env var.
Only loopback calls to ports 8080 / 8082 are real; fakes on other ports are never ledgered."""
import fcntl
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlparse

from core import config, site_guard

LEDGER_NAME = "model_calls.jsonl"
REAL_PORTS = (8080, 8082)
DEFAULT_CAP = 40


class ModelCallCapReached(RuntimeError):
    """The per-session cap of real calls to this port is used up: nothing more is sent."""


def ledger_path(data_dir=None):
    """DARKWATCH_MODEL_LEDGER_DIR (set by the hermetic harnesses when they make REAL calls) wins over everything, so the ONE ledger of the repo (data/) counts those calls too."""
    forced = os.environ.get("DARKWATCH_MODEL_LEDGER_DIR")
    return (Path(forced) if forced else Path(data_dir) if data_dir is not None else config.DATA_DIR) / LEDGER_NAME


def session_id():
    return os.environ.get("DARKWATCH_SESSION_ID") or time.strftime("%Y-%m-%d", time.gmtime())


def cap():
    try:
        return max(0, int(os.environ.get("DARKWATCH_MODEL_CALL_CAP", DEFAULT_CAP)))
    except ValueError:
        return DEFAULT_CAP


def real_port(base_url):
    """The port if base_url is a loopback address on 8080/8082, else None (a fake / test server is not ledgered)."""
    try:
        u = urlparse(base_url or "")
        port = u.port
    except ValueError:
        return None
    return port if port in REAL_PORTS and site_guard.is_loopback_host(u.hostname) else None


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read(data_dir=None):
    path = ledger_path(data_dir)
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def used(port, data_dir=None, session=None):
    sid = session or session_id()
    return sum(1 for r in read(data_dir) if r.get("event") == "call" and r.get("port") == port and r.get("session") == sid)


def begin(port, purpose, requested, data_dir=None):
    """Reserve one call under the cap (flock) and write its `call` line. Raises ModelCallCapReached beyond the cap."""
    path = ledger_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    sid = session_id()
    with open(path, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        n = 0
        for line in fh:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("event") == "call" and r.get("port") == port and r.get("session") == sid:
                n += 1
        if n >= cap():
            raise ModelCallCapReached(f"model-call cap reached for port {port} in session {sid}: {n} >= {cap()} (owner env DARKWATCH_MODEL_CALL_CAP raises it)")
        cid = secrets.token_hex(6)
        fh.seek(0, 2)
        fh.write(json.dumps({"event": "call", "id": cid, "ts": _now(), "session": sid, "port": port, "purpose": str(purpose)[:80], "requested": str(requested)[:80]}, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(path, 0o600)
    return cid


def end(call_id, port, returned, status, latency_s, data_dir=None, outcome=None):
    """The `result` line of a call: returned model name, HTTP status (or an error word), an explicit `outcome` (ok / empty_reply / unexpected_shape / http_error / timeout / connection_error) and latency.
    `returned` is the model field of the reply when it carried one, else null; `outcome` makes an empty or malformed reply unambiguous. Never raises."""
    if outcome is None:
        outcome = "ok" if status == 200 else "http_error" if isinstance(status, int) else str(status)
    try:
        with open(ledger_path(data_dir), "a", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(json.dumps({"event": "result", "id": call_id, "ts": _now(), "port": port, "returned": None if returned is None else str(returned)[:80], "status": status, "outcome": outcome,
                                 "latency_s": round(float(latency_s), 2)}, sort_keys=True) + "\n")
            fh.flush()
    except OSError:
        pass


class tracked:
    """with tracked(base_url, purpose, model) as t: ... t.returned = name; t.status = 200   (no-op for fakes / non-real ports)."""
    def __init__(self, base_url, purpose, requested, data_dir=None):
        self.port, self.purpose, self.requested, self.data_dir = real_port(base_url), purpose, requested, data_dir
        self.returned, self.status, self.id, self.outcome = None, "error", None, None

    def __enter__(self):
        self.t0 = time.time()
        if self.port:
            self.id = begin(self.port, self.purpose, self.requested, self.data_dir)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.port and self.id:
            status = self.status if exc_type is None or self.status != "error" else self.status
            end(self.id, self.port, self.returned, status, time.time() - self.t0, self.data_dir, self.outcome)
        return False


def totals(data_dir=None):
    """{port: {"calls": n, "by_session": {...}, "statuses": {...}}} computed from the ledger file only."""
    out = {}
    res = {r["id"]: r for r in read(data_dir) if r.get("event") == "result"}
    for r in read(data_dir):
        if r.get("event") != "call":
            continue
        o = out.setdefault(r["port"], {"calls": 0, "by_session": {}, "statuses": {}})
        o["calls"] += 1
        o["by_session"][r["session"]] = o["by_session"].get(r["session"], 0) + 1
        st = str(res.get(r["id"], {}).get("status", "no result"))
        o["statuses"][st] = o["statuses"].get(st, 0) + 1
    return out
