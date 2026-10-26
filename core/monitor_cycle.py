"""What one monitor cycle does: session check -> live cycle (newest page, new threads, analysis ...) -> optionally ONE backfill slice
that only uses what is left of the read budget (live always goes first and keeps BACKFILL_HOURLY_RESERVE requests of the hour)."""
import json
import logging

from core import backfill, checkpoints, config, live_monitor, palestine_notify, request_budget, site_guard


WATCH_MAX_FETCH_ATTEMPTS = 3      # a new thread whose fetch keeps failing is tried this many times, then given up (it stays visible in the log of errors)


def _db_max_tid(conn):
    """The highest numeric thread id ('t-123') among the stored threads (0 when none)."""
    row = conn.execute("SELECT MAX(CAST(substr(source_post_id, 3) AS INTEGER)) FROM raw_leaks WHERE source_post_id GLOB 't-[0-9]*'").fetchone()
    return int(row[0] or 0)


def record_unreadable(conn, session_id, live):
    """D-104: remember (union, capped) the ids and a few raw texts of rows whose start date could not be read; the session summary prints the count."""
    if not live.date_unreadable:
        return
    key = f"watch_date_unreadable:{session_id}"
    try:
        old = json.loads(checkpoints.get(conn, key) or "{}")
    except ValueError:
        old = {}
    ids = sorted(set(old.get("ids", [])) | set(live.date_unreadable), key=lambda i: (live_monitor.tid_of(i) or 0, i))[-500:]      # the 500 NEWEST ids (numeric order)
    samples = (list(old.get("samples", [])) + list(live.date_unreadable_samples))[:5]
    checkpoints.set(conn, key, json.dumps({"ids": ids, "samples": samples}))


def record_unfetched(conn, session_id, label, reasons):
    """D-110: after every watch cycle, how many ELIGIBLE candidates (not stored, started within the window) were left unfetched and WHY, so the owner can measure it. A list of snapshots (last 30);
    reasons = {name: count}: catchup_cap (beyond --catchup), stage1_stopped (not tried because stage 1 stopped), stage2_cap (beyond the 3 stage 2 slots), leak_cap (beyond the leak allowance left),
    abnormal_stop (not tried because of the abnormal-page breaker), retry_waiting (failed, will be retried)."""
    key = f"watch_unfetched:{session_id}"
    try:
        history = json.loads(checkpoints.get(conn, key) or "[]")
    except ValueError:
        history = []
    history.append({"cycle": label, "reasons": {k: int(v) for k, v in reasons.items() if v}})
    checkpoints.set(conn, key, json.dumps(history[-30:]))


def catchup_ids(conn, session_id):
    """D-103: ids of the leaks stored by the stage 1 catch-up of a watch session (they do NOT count against --leaks)."""
    try:
        ids = json.loads(checkpoints.get(conn, f"watch_catchup_ids:{session_id}") or "[]")
        return [i for i in ids if isinstance(i, int)]
    except (ValueError, TypeError):
        return []


def session_stored(conn, session):
    """New live leaks of this session that count against --leaks: every live leak since the session baseline, minus the stage 1 catch-up ones (counted from the database; a kill -9 cannot give more)."""
    total = conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0]
    return max(0, total - int(session["baseline"]) - len(catchup_ids(conn, session["id"])))


def make_cycle(conn, site_id, list_source, thread_source, *, data_dir, process_new=None, ensure_session=None,
               with_backfill=False, backfill_max_pages=None, hour_cap=None, pilot=False, session=None):
    """Returns cycle_fn(guard) -> dict summary. Sources must be read-only (GET) scrapers going through fetch_page."""

    def cycle(guard):
        counter = {"n": 0}

        def counted(source):
            def call(*args):
                guard()
                counter["n"] += 1
                return source(*args)
            return call
        if ensure_session is not None:
            guard()
            try:
                ensure_session()
            except Exception as exc:  # noqa: BLE001 - re-raised below; D-112 audit M2: a cycle that dies at the session check must leave a failed run row (the session summary reads scrape_runs)
                if (not isinstance(exc, (live_monitor.FATAL + (live_monitor.MonitorStop, live_monitor.MonitorDone))) or isinstance(exc, live_monitor.SiteMaintenance)) and type(exc).__name__ not in ("PilotCapReached", "KillFlagError"):
                    try:
                        with conn:
                            conn.execute("INSERT INTO scrape_runs (site_id, mode, started_at, finished_at, status, error_log) VALUES (?, 'live', datetime('now'), datetime('now'), 'failed', ?)",
                                         (site_id, json.dumps({"note": f"{type(exc).__name__}: {str(exc)[:120]} (at the session check)"})))
                    except Exception:  # noqa: BLE001
                        pass
                raise
        try:
            palestine_notify.renotify_pending(conn, data_dir=data_dir)      # D-109 audit M4: pushes deferred by analysis-only mode go out at the start of ANY cycle (also a quiet one)
        except Exception:  # noqa: BLE001 - never stops the cycle
            pass
        if session:
            # D-083 SUPERVISED SESSION: like the pilot (newest page(s) only, no walk back, no backfill, no replies) but with the owner's limits of THIS session:
            # `session` = {max_leaks, max_pages, baseline}; the count comes from the database (a kill -9 can never give the session more than max_leaks).
            stored_so_far = session_stored(conn, session)
            left = max(0, int(session["max_leaks"]) - stored_so_far)
            if left == 0:
                raise live_monitor.MonitorDone(f"session complete: {session['max_leaks']} leaks stored")
            extra = {}
            if session.get("watch"):
                # D-092 --watch: the first cycle only marks the current newest rows as seen (no thread is fetched, nothing stored); later cycles store only what is new.
                # The leak cap (counted from the database) and every other guard / cap are the same as in a normal session.
                seen_key = f"watch_seen:{session['id']}"
                raw = checkpoints.get(conn, seen_key)
                max_key, skipped_key = f"watch_max_tid:{session['id']}", f"watch_skipped:{session['id']}"
                if raw is None:
                    catchup = int(session.get("catchup", 0) or 0)
                    stored_max_before = _db_max_tid(conn)
                    live = live_monitor.run_cycle(conn, site_id, counted(list_source), counted(thread_source), guard=guard, baseline_key=seen_key,
                                                  process_new=process_new, catchup_max=catchup, catchup_age_days=config.WATCH_CATCHUP_MAX_AGE_DAYS, stored_tid_max=stored_max_before, pages=int(session["max_pages"]),
                                                  catchup_key=f"watch_catchup_ids:{session['id']}", stage1_key=f"watch_stage1:{session['id']}",
                                                  catchup_delay=tuple(session.get("catchup_delay") or (0, 0)))
                    page_tids = [t for t in (live_monitor.tid_of(i) for i in json.loads(checkpoints.get(conn, seen_key) or "[]")) if t is not None]
                    checkpoints.set(conn, max_key, max([_db_max_tid(conn), *page_tids]))
                    record_unreadable(conn, session["id"], live)
                    record_unfetched(conn, session["id"], "baseline", {"catchup_cap": len(live.catchup_overflow) - len(live.unfetched), "stage1_stopped": len(live.unfetched),
                                                                       "retry_waiting": len(live.catchup_failed)})
                    checkpoints.set(conn, f"watch_overflow:{session['id']}", json.dumps(live.catchup_overflow))      # eligible rows beyond the cap: unseen on purpose, stage 2 takes them (3 per cycle)
                    if live.catchup_leak_ids:
                        checkpoints.set(conn, f"watch_catchup_ids:{session['id']}", json.dumps(sorted(set(catchup_ids(conn, session["id"])) | set(live.catchup_leak_ids))))
                    if live.catchup_failed:
                        checkpoints.set(conn, f"watch_retry:{session['id']}", json.dumps({k: 1 for k in live.catchup_failed}))      # the first attempt failed: 2 more in later cycles
                    return {"session": True, "watch": "baseline", "marked_seen": live.new_found, "live_pages": live.fetched_pages, "live_new": 0,
                            "catchup_stored": len(live.catchup_leak_ids), "catchup_candidates": live.catchup_candidates, "catchup_undated": live.catchup_undated, "date_unreadable": len(live.date_unreadable), "date_unreadable_samples": live.date_unreadable_samples,
                            "catchup_failed": live.catchup_failed, "catchup_overflow": len(live.catchup_overflow), "stage1_stopped": live.stage1_stopped, "ranked_down": live.ranked_down, "list_boundary_crossed": live.list_boundary_crossed, "stored_tid_max": stored_max_before,
                            "session_leaks_stored": stored_so_far, "live_errors": len(live.errors), "analysed": live.analysed, "requests": counter["n"]}
                try:
                    ids = json.loads(raw)
                except ValueError:
                    ids = None
                if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
                    raise ValueError("watch baseline unreadable: refusing to treat every row as new")
                extra["also_known"] = set(ids)
                seen_tids = [t for t in (live_monitor.tid_of(i) for i in ids) if t is not None]
                floor = max(int(checkpoints.get(conn, max_key, 0) or 0), _db_max_tid(conn), *seen_tids)      # FAIL-SAFE (also when the checkpoint is missing): the floor is never below the baseline's own highest id
                extra["tid_floor"] = floor
                retry_key = f"watch_retry:{session['id']}"
                try:
                    retry = {k: int(v) for k, v in json.loads(checkpoints.get(conn, retry_key) or "{}").items()}
                except (ValueError, AttributeError, TypeError):
                    retry = {}
                extra["tid_retry"] = {k for k, n in retry.items() if n < WATCH_MAX_FETCH_ATTEMPTS}
                extra["tid_exhausted"] = {k for k, n in retry.items() if n >= WATCH_MAX_FETCH_ATTEMPTS}
                overflow_key = f"watch_overflow:{session['id']}"
                try:
                    overflow = [i for i in json.loads(checkpoints.get(conn, overflow_key) or "[]") if isinstance(i, str)]
                except ValueError:
                    overflow = []
                if overflow:
                    stored_now = {r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks WHERE source_post_id IN (%s)" % ",".join("?" * len(overflow)), overflow)}
                    overflow = [i for i in overflow if i not in stored_now]
                    checkpoints.set(conn, overflow_key, json.dumps(overflow))
                extra["overflow"] = set(overflow)
                extra["fixed_pages"] = int(session["max_pages"])      # D-105/D-109: exactly this many list pages every watch cycle (+ at most one automatic extra page when the boundary is crossed)
            live = live_monitor.run_cycle(conn, site_id, counted(list_source), counted(thread_source), process_new=process_new, guard=guard,
                                          max_new=left, max_pages=int(session["max_pages"]), newest_first=True, use_frontier=False,
                                          stage2_max=config.WATCH_STAGE2_MAX_PER_CYCLE if session.get("watch") else 0, stage2_age_days=config.WATCH_CATCHUP_MAX_AGE_DAYS, **extra)
            stored_total = stored_so_far + live.stored
            skipped_note = {}
            if session.get("watch"):
                prior = json.loads(checkpoints.get(conn, skipped_key) or "[]")
                merged = sorted(set(prior) | set(live.skipped_ids), key=lambda i: (live_monitor.tid_of(i) or 0, i))[-2000:]
                failed_now = {e[0] for e in live.errors if live_monitor.tid_of(e[0]) is not None}       # new threads whose fetch failed: retried next cycle (up to WATCH_MAX_FETCH_ATTEMPTS)
                keys = list({*retry, *failed_now})
                stored_ids = {r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks WHERE source_post_id IN (%s)" % ",".join("?" * len(keys)), keys)} if keys else set()
                new_retry = {k: v for k, v in retry.items() if k not in stored_ids}
                for k in failed_now:
                    new_retry[k] = new_retry.get(k, 0) + 1
                checkpoints.set(conn, retry_key, json.dumps(dict(list(new_retry.items())[-200:])))
                checkpoints.set(conn, skipped_key, json.dumps(merged))
                checkpoints.set(conn, max_key, max(extra.get("tid_floor", 0), _db_max_tid(conn)))
                record_unreadable(conn, session["id"], live)
                record_unfetched(conn, session["id"], f"cycle {int(checkpoints.get(conn, 'monitor_cycles', 0) or 0) + 1}",
                                 {"stage2_cap": len(live.overflow_deferred), "leak_cap": live.deferred, "abnormal_stop": len(live.unfetched), "retry_waiting": len(failed_now)})
                if live.stage2_ids:
                    checkpoints.set(conn, f"watch_stage2:{session['id']}", json.dumps(sorted(set(json.loads(checkpoints.get(conn, f"watch_stage2:{session['id']}") or "[]")) | set(live.stage2_ids))))
                skipped_note = {"list_boundary_crossed": live.list_boundary_crossed, "auto_pages": live.auto_pages, "ranked_down": live.ranked_down, "overflow_deferred": len(live.overflow_deferred), "date_unreadable": len(live.date_unreadable), "stage2_fetched": live.stage2_ids, "skipped_bumped": live.skipped_bumped, "skipped_total": len(merged), "tid_floor": extra.get("tid_floor"), "retrying": sorted(new_retry)}
                if live.skipped_bumped > 5 * max(1, live.stored):
                    logging.getLogger("darkwatch.watch").warning("watch: the tid guard skipped %d thread(s) and %d were stored: if the floor looks wrong (one huge stored id?) check watch_max_tid", live.skipped_bumped, live.stored)
                if live.skipped_bumped:
                    logging.getLogger("darkwatch.watch").info("watch: %d thread(s) skipped by the tid guard (thread id not above the highest known %s): %s",
                                                              live.skipped_bumped, extra.get("tid_floor"), ", ".join(live.skipped_ids[:10]))
            summary = {**skipped_note, "session": True, "live_pages": live.fetched_pages, "live_new": live.stored, "session_leaks_stored": stored_total,
                       "live_errors": len(live.errors), "analysed": live.analysed, "requests": counter["n"]}
            if stored_total >= int(session["max_leaks"]):
                raise live_monitor.MonitorDone(f"session complete: {session['max_leaks']} leaks stored")
            return summary
        if pilot:
            # PILOT: newest page only, never a walk back, at most the pilot's remaining leak allowance, the newest ones; no backfill
            # L1-02: counted from the DATABASE (not from a counter written at the end of the cycle), so a stop / kill -9 / budget stop in the
            # middle of a cycle can never give the pilot more than PILOT_MAX_LEAKS leaks. --reset-pilot moves the baseline.
            baseline = int(checkpoints.get(conn, "pilot_baseline", 0) or 0)
            stored_so_far = max(0, conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0] - baseline)
            left = max(0, config.PILOT_MAX_LEAKS - stored_so_far)
            if left == 0:
                site_guard.close_gate_if_open(data_dir, f"pilot complete: {config.PILOT_MAX_LEAKS} leaks stored")
                raise live_monitor.MonitorDone(f"pilot complete: {config.PILOT_MAX_LEAKS} leaks stored")
            live = live_monitor.run_cycle(conn, site_id, counted(list_source), counted(thread_source), process_new=process_new, guard=guard,
                                          max_new=left, max_pages=config.PILOT_MAX_PAGES, newest_first=True, use_frontier=False)
            stored_total = stored_so_far + live.stored
            checkpoints.set(conn, "pilot_leaks_stored", stored_total)  # informational (--status); the cap uses the database
            summary = {"pilot": True, "live_pages": live.fetched_pages, "live_new": live.stored, "pilot_leaks_stored": stored_total,
                       "live_errors": len(live.errors), "analysed": live.analysed, "requests": counter["n"]}
            if stored_total >= config.PILOT_MAX_LEAKS:
                checkpoints.set(conn, "pilot_done", f"{config.PILOT_MAX_LEAKS} leaks")
                site_guard.close_gate_if_open(data_dir, f"pilot complete: {config.PILOT_MAX_LEAKS} leaks stored")  # PILOT_DONE.flag from code
                raise live_monitor.MonitorDone(f"pilot complete: {config.PILOT_MAX_LEAKS} leaks stored")
            return summary
        live = live_monitor.run_cycle(conn, site_id, counted(list_source), counted(thread_source), process_new=process_new, guard=guard)
        summary = {"live_pages": live.fetched_pages, "live_new": live.stored, "live_deferred": live.deferred,
                   "live_errors": len(live.errors), "analysed": live.analysed, "backfill_pages": 0, "requests": counter["n"]}
        if with_backfill:
            done_pages = int(backfill.checkpoints.get(conn, backfill.CHECKPOINT_KEY, 0) or 0)
            if backfill_max_pages is not None and done_pages >= backfill_max_pages:
                summary["backfill"] = "trial limit reached"
            elif request_budget.remaining_hour(data_dir, hour_cap) >= config.BACKFILL_HOURLY_RESERVE:
                start = counter["n"]

                def stop_slice():
                    guard()
                    return (counter["n"] - start >= config.BACKFILL_SLICE_REQUESTS
                            or request_budget.remaining_hour(data_dir, hour_cap) < config.BACKFILL_HOURLY_RESERVE
                            or (backfill_max_pages is not None
                                and int(backfill.checkpoints.get(conn, backfill.CHECKPOINT_KEY, 0) or 0) >= backfill_max_pages))
                result = backfill.run_backfill(conn, site_id, counted(list_source), counted(thread_source), should_stop=stop_slice)
                summary.update(backfill_pages=len(result.pages_visited), backfill_new=result.threads_new, backfill_stopped=result.stopped_reason)
                summary["requests"] = counter["n"]
            else:
                summary["backfill"] = "no budget left after the live reserve"
        return summary
    return cycle
