"""Owner review state of an alert: new | seen | confirmed | false_positive.

This is the ONLY write the dashboard triggers, and it lives here (not in dashboard/) so the dashboard code itself stays
read-only on the database. Setting a state also sets the legacy `acknowledged` flag (anything but 'new' = acknowledged).
"""
from datetime import datetime, timezone

from core import db

STATES = ("new", "seen", "confirmed", "false_positive")


def set_state(db_path, alert_id, state, note=None):
    """Returns True if an alert was changed. Raises ValueError for an unknown state."""
    if state not in STATES:
        raise ValueError(f"unknown alert state {state!r}")
    conn = db.connect(db_path)
    try:
        with conn:
            cur = conn.execute("UPDATE alerts SET state = ?, state_updated_at = ?, state_note = ?, acknowledged = ? WHERE id = ?",
                               (state, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), (note or None) and note[:300],
                                int(state != "new"), int(alert_id)))
        return cur.rowcount == 1
    finally:
        conn.close()
