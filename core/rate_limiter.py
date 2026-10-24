"""Site rate limiter: one shared turn clock in its OWN file data/rate_limiter.db (never darkwatch.db).

Every site request (read or reply) calls wait_turn(kind) first. The turn is reserved inside
BEGIN EXCLUSIVE (short lock, safe across processes), then the caller sleeps until its slot.
"""
import random
import sqlite3
import time
from pathlib import Path

from core import config, request_budget

KIND_RANGES = {"read": config.READ_DELAY_RANGE, "reply": config.REPLY_DELAY_RANGE}
LOCK_TIMEOUT_S = 120

_SCHEMA = """
CREATE TABLE IF NOT EXISTS site_rate_limiter (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  last_request_at REAL NOT NULL
);
INSERT OR IGNORE INTO site_rate_limiter (id, last_request_at) VALUES (1, 0.0);
"""

_state = {"data_dir": None, "scale": 1.0, "pilot_cap": None, "cap_kind": "pilot"}


def configure(data_dir=None, scale=1.0, pilot_cap=None, cap_kind="pilot"):
    """Choose the data dir holding rate_limiter.db. `scale` shrinks delays (tests only). `pilot_cap`: lifetime cap of reads for
    the pilot (every read then also counts against it and raises PilotCapReached when it is used up)."""
    _state["data_dir"] = Path(data_dir) if data_dir else config.DATA_DIR
    _state["scale"] = float(scale)
    _state["pilot_cap"] = pilot_cap
    _state["cap_kind"] = cap_kind        # D-083: a supervised session counts its OWN document reads (`session:<id>`), never the pilot counter
    return db_path()


def require_session_cap(session_id):
    """D-086: a process running a supervised session may read the real site ONLY through that session's own document-read cap."""
    from core.site_guard import RealSiteRefused
    if _state["cap_kind"] != f"session:{session_id}" or not _state["pilot_cap"]:
        raise RealSiteRefused("the session gate permits reads only through the session's own read counter and cap (rate_limiter is not configured for it)")


def db_path():
    return (_state["data_dir"] or config.DATA_DIR) / "rate_limiter.db"


def _connect():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=LOCK_TIMEOUT_S, isolation_level=None)
    conn.executescript(_SCHEMA)
    return conn


def wait_turn(kind, rng=random.uniform, sleep=time.sleep, now=time.time):
    """Block until this caller's turn. kind: 'read' (2-5 s) or 'reply' (5-15 s). Returns seconds waited."""
    if kind not in KIND_RANGES:
        raise ValueError(f"unknown request kind {kind!r}")
    if kind == "read":  # hard hourly / daily budget on every site read (raises BudgetExhausted; nothing is reserved then)
        if _state["pilot_cap"]:
            request_budget.charge_total(_state["data_dir"], _state["cap_kind"], _state["pilot_cap"])
        request_budget.charge(_state["data_dir"], "read")
    lo, hi = KIND_RANGES[kind]
    delay = rng(lo, hi) * _state["scale"]
    conn = _connect()
    try:
        conn.execute("BEGIN EXCLUSIVE")
        last = conn.execute("SELECT last_request_at FROM site_rate_limiter WHERE id = 1").fetchone()[0]
        started = now()
        if last > started + 4 * KIND_RANGES[kind][1]:  # L4-06: a wall clock that stepped back (NTP, WSL resume) must not freeze the caller
            last = started
        slot = max(started, last + delay)
        conn.execute("UPDATE site_rate_limiter SET last_request_at = ? WHERE id = 1", (float(slot),))
        conn.execute("COMMIT")
    finally:
        conn.close()
    wait = slot - started
    if wait > 0:
        sleep(wait)
    return max(wait, 0.0)
