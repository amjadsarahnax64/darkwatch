"""Discord policy for Palestine leaks (P12-E): ONE compact message per CRITICAL leak, nothing else.

* Only severity 'critical' (new alert, or an alert upgraded to critical by a later pass); everything else stays on the dashboard.
* At most DISCORD_PALESTINE_MAX_PER_HOUR / _PER_DAY (rolling, persisted in request_budget.db); leaks over the cap are counted and
  announced as `suppressed_before=N` in the next message that goes out. The alert itself always exists in the database.
* The text carries ids and numbers only (leak id, score, origin, dashboard path): never a title, a company, a link or any leak content.
* Best effort: never raises, never stops the pipeline; a failed send is retried by the next pass over the same leak.
"""
from core import checkpoints, config, discord_notify, request_budget

NOTIFY = None  # None = Discord (core.discord_notify.send_alert); tests replace it so no test can reach the network


def notify_critical(conn, leak, severity_score, *, data_dir=None):
    """Returns 'sent' | 'suppressed' | 'already' | 'failed'."""
    try:
        marker = f"discord_palestine:{leak['id']}"
        if checkpoints.get(conn, marker) is not None:
            return "already"
        used_hour, used_day = request_budget.usage(data_dir, "discord_palestine"), None
        if used_hour[0] >= config.DISCORD_PALESTINE_MAX_PER_HOUR or used_hour[1] >= config.DISCORD_PALESTINE_MAX_PER_DAY:
            checkpoints.set(conn, marker, "suppressed")
            checkpoints.set(conn, "discord_palestine_suppressed", int(checkpoints.get(conn, "discord_palestine_suppressed", 0) or 0) + 1)
            return "suppressed"
        fields = {"leak": leak["id"], "score": severity_score, "origin": leak["origin"] if "origin" in leak.keys() else "?", "see": f"/leaks/{leak['id']}"}
        pending = int(checkpoints.get(conn, "discord_palestine_suppressed", 0) or 0)
        if pending:
            fields["suppressed_before"] = pending
        ok = (NOTIFY or discord_notify.send_alert)(discord_notify.format_alert("CRITICAL", "palestine leak", **fields))
        if ok:
            try:
                request_budget.charge(data_dir, "discord_palestine", 10**6, 10**6)  # charged only for a message that really went out
            except request_budget.BudgetExhausted:
                pass
            checkpoints.set(conn, marker, "sent")
            checkpoints.set(conn, "discord_palestine_suppressed", 0)
            return "sent"
        return "failed"
    except Exception:  # noqa: BLE001 - an alert problem never stops the pipeline
        return "failed"
