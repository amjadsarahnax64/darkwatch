"""Hard budget on site READS (live + backfill + session checks together), persisted in its own file
data/request_budget.db so a restart (or a crash) can never reset it. Rolling windows: READ_MAX_PER_HOUR / READ_MAX_PER_DAY.
Charged inside rate_limiter.wait_turn('read'), i.e. for every request that goes through fetch_page.
"""
import sqlite3
import time
from pathlib import Path

from core import config

HOUR, DAY = 3600, 86400
FUTURE_SLACK = 300  # rows dated more than this in the future (the clock was wrong) are discarded, they must never lock the budget


class BudgetExhausted(RuntimeError):
    """The hourly or daily read budget is used up. Not a block and not an item failure: the caller must stop and wait."""

    def __init__(self, which, retry_after):
        super().__init__(f"read budget exhausted ({which}); free again in about {int(retry_after)} s")
        self.which, self.retry_after = which, retry_after


def path_for(data_dir=None):
    return (Path(data_dir) if data_dir else config.DATA_DIR) / "request_budget.db"


def _connect(data_dir):
    path = path_for(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=60, isolation_level=None)
    conn.execute("CREATE TABLE IF NOT EXISTS request_log (ts REAL NOT NULL, kind TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_request_log_ts ON request_log(ts)")
    return conn


def charge(data_dir=None, kind="read", hour_cap=None, day_cap=None, now=time.time):
    """Count one request or raise BudgetExhausted (nothing is counted then). Atomic across processes."""
    hour_cap = config.READ_MAX_PER_HOUR if hour_cap is None else hour_cap
    day_cap = config.READ_MAX_PER_DAY if day_cap is None else day_cap
    stamp = now()
    conn = _connect(data_dir)
    try:
        conn.execute("BEGIN EXCLUSIVE")
        conn.execute("DELETE FROM request_log WHERE ts < ? OR ts > ?", (stamp - 2 * DAY, stamp + FUTURE_SLACK))  # old rows and rows from a clock that ran ahead
        for window, cap, label in ((HOUR, hour_cap, "hour"), (DAY, day_cap, "day")):
            rows = [r[0] for r in conn.execute("SELECT ts FROM request_log WHERE kind = ? AND ts > ? ORDER BY ts", (kind, stamp - window))]
            if len(rows) >= cap:
                conn.execute("ROLLBACK")
                raise BudgetExhausted(label, max(1.0, rows[len(rows) - cap] + window - stamp))
        conn.execute("INSERT INTO request_log (ts, kind) VALUES (?, ?)", (stamp, kind))
        conn.execute("COMMIT")
    finally:
        conn.close()


def usage(data_dir=None, kind="read", now=time.time):
    """(used in the last hour, used in the last 24 h) - read only, safe for the dashboard."""
    path = path_for(data_dir)
    if not path.is_file():
        return 0, 0
    stamp = now()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        count = lambda window: conn.execute("SELECT COUNT(*) FROM request_log WHERE kind = ? AND ts > ? AND ts <= ?", (kind, stamp - window, stamp + FUTURE_SLACK)).fetchone()[0]  # noqa: E731
        return count(HOUR), count(DAY)
    except sqlite3.OperationalError:
        return 0, 0
    finally:
        conn.close()


def remaining_hour(data_dir=None, hour_cap=None, now=time.time):
    cap = config.READ_MAX_PER_HOUR if hour_cap is None else hour_cap
    return max(0, cap - usage(data_dir, now=now)[0])


class PilotCapReached(BudgetExhausted):
    """The lifetime request cap of the pilot is used up: not a wait, the pilot is over (the monitor ends cleanly)."""

    def __init__(self, cap):
        RuntimeError.__init__(self, f"pilot request cap reached ({cap} reads)")
        self.which, self.retry_after = "pilot", 0


def charge_total(data_dir, kind, cap):
    """Lifetime counter (no time window): count one request or raise PilotCapReached. Atomic across processes, persisted."""
    conn = _connect(data_dir)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS lifetime_counters (kind TEXT PRIMARY KEY, n INTEGER NOT NULL)")
        conn.execute("BEGIN EXCLUSIVE")
        row = conn.execute("SELECT n FROM lifetime_counters WHERE kind = ?", (kind,)).fetchone()
        used = row[0] if row else 0
        if used >= cap:
            conn.execute("ROLLBACK")
            raise PilotCapReached(cap)
        conn.execute("INSERT INTO lifetime_counters (kind, n) VALUES (?, 1) ON CONFLICT(kind) DO UPDATE SET n = n + 1", (kind,))
        conn.execute("COMMIT")
    finally:
        conn.close()


def bump_total(data_dir, kind):
    """Add one to a persisted lifetime counter (no cap): used for failure counters that are reset on success."""
    conn = _connect(data_dir)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS lifetime_counters (kind TEXT PRIMARY KEY, n INTEGER NOT NULL)")
        conn.execute("INSERT INTO lifetime_counters (kind, n) VALUES (?, 1) ON CONFLICT(kind) DO UPDATE SET n = n + 1", (kind,))
    finally:
        conn.close()


def total_used(data_dir, kind):
    path = path_for(data_dir)
    if not path.is_file():
        return 0
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        row = conn.execute("SELECT n FROM lifetime_counters WHERE kind = ?", (kind,)).fetchone()
        return row[0] if row else 0
    except sqlite3.OperationalError:
        return 0
    finally:
        conn.close()


def reset_total_prefix(data_dir, prefix):
    """Delete every lifetime counter whose kind starts with `prefix` (e.g. the per-leak image counters)."""
    conn = _connect(data_dir)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS lifetime_counters (kind TEXT PRIMARY KEY, n INTEGER NOT NULL)")
        conn.execute("DELETE FROM lifetime_counters WHERE kind LIKE ? ESCAPE '\\'", (prefix.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%',))
    finally:
        conn.close()


def reset_total(data_dir, kind):
    conn = _connect(data_dir)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS lifetime_counters (kind TEXT PRIMARY KEY, n INTEGER NOT NULL)")
        conn.execute("DELETE FROM lifetime_counters WHERE kind = ?", (kind,))
    finally:
        conn.close()


# ---- counter of requests that went to a NON-loopback host (must stay 0 until the pilot gate is opened) --------------------
def _real_conn(data_dir):
    conn = _connect(data_dir)
    conn.execute("CREATE TABLE IF NOT EXISTS real_host_requests (ts REAL NOT NULL)")
    if "resource_type" not in {r[1] for r in conn.execute("PRAGMA table_info(real_host_requests)")}:
        conn.execute("ALTER TABLE real_host_requests ADD COLUMN resource_type TEXT")   # D-072: older rows stay NULL = unknown
    return conn


def record_real(data_dir=None, now=time.time, resource_type=None):
    conn = _real_conn(data_dir)
    try:
        conn.execute("INSERT INTO real_host_requests (ts, resource_type) VALUES (?, ?)", (now(), resource_type))
    finally:
        conn.close()


def count_real(data_dir=None):
    """(requests to non-loopback hosts ever recorded, timestamp of the last one or None). Read only."""
    path = path_for(data_dir)
    if not path.is_file():
        return 0, None
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        return conn.execute("SELECT COUNT(*), MAX(ts) FROM real_host_requests").fetchone()
    except sqlite3.OperationalError:
        return 0, None
    finally:
        conn.close()


def count_real_by_type(data_dir=None):
    """{resource_type or 'unknown': n} of the requests recorded to non-loopback hosts. Read only."""
    path = path_for(data_dir)
    if not path.is_file():
        return {}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        out = {}
        for k, n in conn.execute("SELECT resource_type, COUNT(*) FROM real_host_requests GROUP BY 1"):
            out[k or "unknown"] = out.get(k or "unknown", 0) + n
        return out
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()
