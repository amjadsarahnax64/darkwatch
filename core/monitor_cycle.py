"""What one monitor cycle does: session check -> live cycle (newest page, new threads, analysis ...) -> optionally ONE backfill slice
that only uses what is left of the read budget (live always goes first and keeps BACKFILL_HOURLY_RESERVE requests of the hour)."""
import json
import logging

from core import backfill, checkpoints, config, live_monitor, request_budget, site_guard


def _db_max_tid(conn):
    """The highest numeric thread id ('t-123') among the stored threads (0 when none)."""
    row = conn.execute("SELECT MAX(CAST(substr(source_post_id, 3) AS INTEGER)) FROM raw_leaks WHERE source_post_id GLOB 't-[0-9]*'").fetchone()
    return int(row[0] or 0)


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
            ensure_session()
        if session:
            # D-083 SUPERVISED SESSION: like the pilot (newest page(s) only, no walk back, no backfill, no replies) but with the owner's limits of THIS session:
            # `session` = {max_leaks, max_pages, baseline}; the count comes from the database (a kill -9 can never give the session more than max_leaks).
            stored_so_far = max(0, conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0] - int(session["baseline"]))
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
                    live = live_monitor.run_cycle(conn, site_id, counted(list_source), counted(thread_source), guard=guard, baseline_key=seen_key)
                    page_tids = [t for t in (live_monitor.tid_of(i) for i in json.loads(checkpoints.get(conn, seen_key) or "[]")) if t is not None]
                    checkpoints.set(conn, max_key, max([_db_max_tid(conn), *page_tids]))
                    return {"session": True, "watch": "baseline", "marked_seen": live.new_found, "live_pages": live.fetched_pages, "live_new": 0,
                            "session_leaks_stored": stored_so_far, "live_errors": 0, "analysed": 0, "requests": counter["n"]}
                try:
                    ids = json.loads(raw)
                except ValueError:
                    ids = None
                if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
                    raise ValueError("watch baseline unreadable: refusing to treat every row as new")
                extra["also_known"] = set(ids)
                floor = max(int(checkpoints.get(conn, max_key, 0) or 0), _db_max_tid(conn))      # FAIL-SAFE: a thread id not above the highest known one is skipped, never fetched
                extra["tid_floor"] = floor
            live = live_monitor.run_cycle(conn, site_id, counted(list_source), counted(thread_source), process_new=process_new, guard=guard,
                                          max_new=left, max_pages=int(session["max_pages"]), newest_first=True, use_frontier=False, **extra)
            stored_total = stored_so_far + live.stored
            skipped_note = {}
            if session.get("watch"):
                prior = json.loads(checkpoints.get(conn, skipped_key) or "[]")
                merged = sorted(set(prior) | set(live.skipped_ids))[-2000:]
                checkpoints.set(conn, skipped_key, json.dumps(merged))
                checkpoints.set(conn, max_key, max(extra.get("tid_floor", 0), _db_max_tid(conn)))
                skipped_note = {"skipped_bumped": live.skipped_bumped, "skipped_total": len(merged), "tid_floor": extra.get("tid_floor")}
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
