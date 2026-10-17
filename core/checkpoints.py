"""Generic checkpoints (table checkpoints(key, value, updated_at)): resume points of long operations."""
from datetime import datetime, timezone


def get(conn, key, default=None):
    row = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set(conn, key, value):  # noqa: A001 - mirrors dict.set style
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with conn:
        conn.execute(
            "INSERT INTO checkpoints (key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key, str(value), now))
