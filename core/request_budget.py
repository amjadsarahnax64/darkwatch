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
