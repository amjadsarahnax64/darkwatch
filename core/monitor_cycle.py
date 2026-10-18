"""What one monitor cycle does: session check -> live cycle (newest page, new threads, analysis ...) -> optionally ONE backfill slice
that only uses what is left of the read budget (live always goes first and keeps BACKFILL_HOURLY_RESERVE requests of the hour)."""
from core import backfill, config, live_monitor, request_budget


def make_cycle(conn, site_id, list_source, thread_source, *, data_dir, process_new=None, ensure_session=None,
               with_backfill=False, backfill_max_pages=None, hour_cap=None):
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
