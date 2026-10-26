"""Discord policy for Palestine leaks (P12-E): ONE compact message per CRITICAL leak, nothing else.

* Only severity 'critical' (new alert, or an alert upgraded to critical by a later pass); everything else stays on the dashboard.
* At most DISCORD_PALESTINE_MAX_PER_HOUR / _PER_DAY (rolling, persisted in request_budget.db). D-110: a leak over the limit WAITS (`discord_pending:<id>` = cap_wait) and is sent by
  renotify_pending() at the start of a later cycle, in order, once the window has room; it is never dropped or counted as suppressed. The alert itself always exists in the database.
* The text carries ids and numbers only (leak id, score, origin, dashboard path): never a title, a company, a link or any leak content.
* Best effort: never raises, never stops the pipeline; a failed send is retried by the next pass over the same leak.
"""
from core import analysis_mode, block_detector, checkpoints, config, discord_notify, request_budget

NOTIFY = None  # None = Discord (core.discord_notify.send_alert); tests replace it so no test can reach the network


def notify_critical(conn, leak, severity_score, *, data_dir=None):
    """Returns 'sent' | 'deferred_cap' (over the limit: waits) | 'deferred' (analysis-only mode) | 'already' | 'failed'."""
    try:
        marker = f"discord_palestine:{leak['id']}"
        if checkpoints.get(conn, marker) is not None:
            return "already"
        if analysis_mode.is_on():      # D-109: analysis-only mode sends NOTHING; the push is remembered and re-sent by renotify_pending() once the flag is cleared (the alert row exists already)
            checkpoints.set(conn, f"discord_pending:{leak['id']}", "analysis_only")
            return "deferred"
        used_hour, used_day = request_budget.usage(data_dir, "discord_palestine"), None
        if used_hour[0] >= config.DISCORD_PALESTINE_MAX_PER_HOUR or used_hour[1] >= config.DISCORD_PALESTINE_MAX_PER_DAY:
            # D-110 (owner): a Palestine-critical push over the hourly / daily limit WAITS for the next window (it stays `discord_pending`, no marker, no suppressed counter);
            # renotify_pending() sends it at the start of a later cycle. (Other alert types are not handled here and keep their behaviour.)
            checkpoints.set(conn, f"discord_pending:{leak['id']}", "cap_wait")
            return "deferred_cap"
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
            checkpoints.set(conn, f"discord_pending:{leak['id']}", "done:sent")
            return "sent"
        return "failed"
    except Exception:  # noqa: BLE001 - an alert problem never stops the pipeline
        return "failed"


def pending_ids(conn):
    """Leak ids whose critical Palestine push was deferred by analysis-only mode and not sent yet."""
    out = []
    for (key,) in conn.execute("SELECT key FROM checkpoints WHERE key LIKE 'discord_pending:%' AND value IN ('analysis_only', 'cap_wait')"):
        try:
            out.append(int(key.split(":", 1)[1]))
        except ValueError:
            continue
    return sorted(out)


def renotify_pending(conn, *, data_dir=None, apply=True):
    """D-109: re-send the pushes that analysis-only mode deferred. Returns [(leak_id, result)] with result 'would_send' (dry run) | 'sent' | 'suppressed' | 'already' | 'failed' | 'gone'.
    Same policy as always (one compact message per critical leak, hourly / daily caps, ids and numbers only). Does nothing while analysis-only mode is on."""
    out = []
    if analysis_mode.is_on():
        return out
    try:
        block_detector.guard_all_flags(data_dir)       # audit L7: no push while BLOCKED.flag / a KILL flag exists (the owner clears it first)
    except block_detector.BlockedError:
        return out
    for lid in pending_ids(conn):
        leak = conn.execute("SELECT * FROM leaks WHERE id = ?", (lid,)).fetchone()
        alert = conn.execute("SELECT severity FROM alerts WHERE leak_id = ? AND alert_type = 'palestine_leak'", (lid,)).fetchone()
        if leak is None or alert is None or alert[0] != "critical":
            if apply:
                checkpoints.set(conn, f"discord_pending:{lid}", "gone")
            out.append((lid, "gone"))
            continue
        if not apply:
            out.append((lid, "would_send"))
            continue
        score = conn.execute("SELECT severity_score FROM leak_analysis WHERE leak_id = ? ORDER BY analyzed_at DESC, id DESC LIMIT 1", (lid,)).fetchone()
        result = notify_critical(conn, leak, score[0] if score else None, data_dir=data_dir)
        if result in ("sent", "already"):
            checkpoints.set(conn, f"discord_pending:{lid}", "done:" + result)
        elif result == "deferred_cap":
            out.append((lid, result))
            break                                     # the limit is used up: the rest waits for the next window as well (order is kept)
        out.append((lid, result))
    return out
