"""Discord policy for Palestine leaks (P12-E): ONE compact message per CRITICAL leak, nothing else.

* Only severity 'critical' (new alert, or an alert upgraded to critical by a later pass); everything else stays on the dashboard.
* At most DISCORD_PALESTINE_MAX_PER_HOUR / _PER_DAY (rolling, persisted in request_budget.db). D-110: a leak over the limit WAITS (`discord_pending:<id>` = cap_wait) and is sent by
  renotify_pending() at the start of a later cycle, in order, once the window has room; it is never dropped or counted as suppressed. The alert itself always exists in the database.
* The text carries ids and numbers only (leak id, score, origin, dashboard path): never a title, a company, a link or any leak content.
* Best effort: never raises, never stops the pipeline; a failed send is retried by the next pass over the same leak.
"""
from core import analysis_mode, block_detector, checkpoints, config, discord_notify, request_budget

NOTIFY = None  # None = Discord (core.discord_notify.send_alert); tests replace it so no test can reach the network


def _send(conn, leak, severity_score, data_dir):
    """The send itself (no ordering): 'sent' | 'deferred_cap' | 'deferred' | 'already' | 'failed'. A failed send leaves the leak `discord_pending` (send_failed) so a later cycle retries it."""
    try:
        marker = f"discord_palestine:{leak['id']}"
        if checkpoints.get(conn, marker) is not None:
            return "already"
        if analysis_mode.is_on():      # D-109: analysis-only mode sends NOTHING; the push is remembered and re-sent by renotify_pending() once the flag is cleared (the alert row exists already)
            checkpoints.set(conn, f"discord_pending:{leak['id']}", "analysis_only")
            return "deferred"
        used_hour = request_budget.usage(data_dir, "discord_palestine")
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
            checkpoints.set(conn, marker, "sent")                         # FIRST: the message went out, never send it twice (audit M2)
            checkpoints.set(conn, f"discord_pending:{leak['id']}", "done:sent")
            try:
                request_budget.charge(data_dir, "discord_palestine", 10**6, 10**6)  # charged only for a message that really went out
            except Exception:  # noqa: BLE001 - a locked budget database must not make the next pass send the same message again
                pass
            checkpoints.set(conn, "discord_palestine_suppressed", 0)
            return "sent"
        checkpoints.set(conn, f"discord_pending:{leak['id']}", "send_failed")      # audit M1: a failed first send is retried by a later cycle, not lost
        return "failed"
    except Exception:  # noqa: BLE001 - an alert problem never stops the pipeline
        try:
            if checkpoints.get(conn, f"discord_palestine:{leak['id']}") is None:
                checkpoints.set(conn, f"discord_pending:{leak['id']}", "send_failed")
        except Exception:  # noqa: BLE001
            pass
        return "failed"


def notify_critical(conn, leak, severity_score, *, data_dir=None):
    """Returns 'sent' | 'deferred_cap' (over the limit, or older pushes are still waiting: waits) | 'deferred' (analysis-only mode) | 'already' | 'failed'.
    ORDER (audit L2): older leaks that are still pending go first; if any of them cannot go out now, this one queues behind them."""
    try:
        if not analysis_mode.is_on():
            for lid in [i for i in pending_ids(conn) if i < leak["id"]]:
                res = _renotify_one(conn, lid, True, data_dir)
                if res in ("deferred_cap", "failed"):
                    checkpoints.set(conn, f"discord_pending:{leak['id']}", "cap_wait" if res == "deferred_cap" else "send_failed")
                    return "deferred_cap"
    except Exception:  # noqa: BLE001 - never stops the pipeline
        pass
    return _send(conn, leak, severity_score, data_dir)


PENDING_STATES = ("analysis_only", "cap_wait", "send_failed")


def pending_ids(conn):
    """Leak ids whose critical Palestine push was deferred (analysis-only mode, over the limit, or a failed send) and not sent yet."""
    out = []
    marks = ",".join("?" * len(PENDING_STATES))
    for (key,) in conn.execute(f"SELECT key FROM checkpoints WHERE key LIKE 'discord_pending:%' AND value IN ({marks})", PENDING_STATES):
        try:
            out.append(int(key.split(":", 1)[1]))
        except ValueError:
            continue
    return sorted(out)


def _renotify_one(conn, lid, apply, data_dir):
    leak = conn.execute("SELECT * FROM leaks WHERE id = ?", (lid,)).fetchone()
    alert = conn.execute("SELECT severity FROM alerts WHERE leak_id = ? AND alert_type = 'palestine_leak'", (lid,)).fetchone()
    if leak is None or alert is None or alert[0] != "critical":
        if apply:
            checkpoints.set(conn, f"discord_pending:{lid}", "gone")
        return "gone"
    if not apply:
        return "would_send"
    score = conn.execute("SELECT severity_score FROM leak_analysis WHERE leak_id = ? ORDER BY analyzed_at DESC, id DESC LIMIT 1", (lid,)).fetchone()
    result = _send(conn, leak, score[0] if score else None, data_dir)
    if result in ("sent", "already"):
        checkpoints.set(conn, f"discord_pending:{lid}", "done:" + result)
    return result


def renotify_pending(conn, *, data_dir=None, apply=True):
    """D-109/D-110: re-send the pushes that were deferred (analysis-only mode, over the hourly / daily limit, or a failed send), OLDEST FIRST. Returns [(leak_id, result)] with result
    'would_send' (dry run) | 'sent' | 'already' | 'deferred_cap' | 'failed' | 'gone'. The loop stops at the first one that cannot go out (limit still used up / Discord down) so the order is kept.
    Same policy as always (one compact message per critical leak, ids and numbers only). Does nothing while analysis-only mode is on or a BLOCKED / KILL flag exists."""
    out = []
    if analysis_mode.is_on():
        return out
    try:
        block_detector.guard_all_flags(data_dir)       # audit L7: no push while BLOCKED.flag / a KILL flag exists (the owner clears it first)
    except block_detector.BlockedError:
        return out
    for lid in pending_ids(conn):
        result = _renotify_one(conn, lid, apply, data_dir)
        out.append((lid, result))
        if result in ("deferred_cap", "failed"):
            break
    return out
