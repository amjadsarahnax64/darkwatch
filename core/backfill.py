"""Backfill: one-time READ-ONLY archive of the whole forum list, resumable, started manually.

Rules (owner decisions, F6): the page count is read from the page on every page and never hard-coded;
the checkpoint `backfill_list_last_page` is written after every completed page; GET only (the sources
are read-only scrapers); a bad thread or page never stops the batch ({status, reason} per item), but a
block (BlockedError), a refused host (RealSiteRefused) or a kill switch stops everything at once.
Threads already stored are not fetched again (race-safe INSERT OR IGNORE + rowcount in core.dedup).
"""
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

from core import checkpoints, config, dedup
from core.block_detector import BlockedError
from core.site_guard import RealSiteRefused

CHECKPOINT_KEY = "backfill_list_last_page"
FAILED_KEY = "backfill_failed_pages"
FATAL = (BlockedError, RealSiteRefused)  # these stop the whole run, never counted as an item failure


@dataclass
class BackfillResult:
    pages_visited: list = field(default_factory=list)
    threads_new: int = 0
    threads_duplicate: int = 0
    thread_errors: list = field(default_factory=list)  # (page, source_post_id, reason)
    page_errors: list = field(default_factory=list)  # (page, reason)
    last_page: int = 0
    total_pages: int | None = None
    stopped_reason: str = "completed"  # completed | max_pages | kill_switch | stop_requested | page_count_unknown


def _killed():
    return (not config.ENABLE_BACKFILL) or config.is_killed("backfill")


def _failed_pages(conn):
    try:
        return sorted(set(json.loads(checkpoints.get(conn, FAILED_KEY, "[]"))))
    except ValueError:
        return []


def _process_page(conn, site_id, page_no, list_source, thread_source, result, run_id, should_stop):
    """Fetch one list page and store its threads. Returns True if the page was processed completely."""
    listing = list_source(page_no)
    if listing.total_pages is not None:
        result.total_pages = listing.total_pages
    if not listing.threads:
        raise ValueError("list page without any thread rows")  # selector drift or an empty page: not silently 'done'
    for row in listing.threads:
        if _killed():
            result.stopped_reason = "kill_switch"
            return False
        if should_stop():
            result.stopped_reason = "stop_requested"
            return False
        try:
            if conn.execute("SELECT 1 FROM raw_leaks WHERE source_post_id = ?", (row.source_post_id,)).fetchone():
                conn.execute("UPDATE leaks SET last_seen_at = ? WHERE site_id = ? AND external_id = ?",
                             (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), site_id, row.source_post_id))
                conn.commit()
                result.threads_duplicate += 1
                continue
            data = thread_source(row)
            data.views, data.replies = row.views, row.replies
            stored = dedup.store_thread(conn, site_id, data, run_id)
            if stored.status == "new":
                result.threads_new += 1
            else:
                result.threads_duplicate += 1
        except FATAL:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad thread never stops the batch
            result.thread_errors.append((page_no, row.source_post_id, type(exc).__name__))
    return True


def run_backfill(conn, site_id, list_source, thread_source, *, max_pages=None, should_stop=lambda: False):
    """Run (or resume) the backfill. list_source(page_no) -> ListPage, thread_source(ThreadRow) -> ThreadData."""
    result = BackfillResult()
    last = int(checkpoints.get(conn, CHECKPOINT_KEY, 0) or 0)
    result.last_page = last
    started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with conn:
        run_id = conn.execute("INSERT INTO scrape_runs (site_id, mode, started_at, status) VALUES (?, 'backfill_list', ?, 'running')",
                              (site_id, started)).lastrowid
    status = "completed"
    try:
        queue = _failed_pages(conn)  # pages that failed earlier are retried first
        page_no = last + 1
        while True:
            if _killed():
                result.stopped_reason = "kill_switch"
                break
            if should_stop():
                result.stopped_reason = "stop_requested"
                break
            if max_pages is not None and len(result.pages_visited) >= max_pages:
                result.stopped_reason = "max_pages"
                break
            retry = bool(queue)
            target = queue.pop(0) if retry else page_no
            if not retry and result.total_pages is not None and target > result.total_pages:
                break
            result.pages_visited.append(target)
            try:
                done = _process_page(conn, site_id, target, list_source, thread_source, result, run_id, should_stop)
            except FATAL:
                status = "halted_block"
                raise
            except Exception as exc:  # noqa: BLE001 - a failed page is recorded and retried by the next run
                result.page_errors.append((target, type(exc).__name__))
                failed = set(_failed_pages(conn)) | {target}
                checkpoints.set(conn, FAILED_KEY, json.dumps(sorted(failed)))
                done = True
                if not retry:
                    last = max(last, target)
                    checkpoints.set(conn, CHECKPOINT_KEY, last)
                    page_no = target + 1
                continue
            if not done:
                break
            if retry:
                checkpoints.set(conn, FAILED_KEY, json.dumps([p for p in _failed_pages(conn) if p != target]))
            else:
                last = target
                checkpoints.set(conn, CHECKPOINT_KEY, last)  # after EVERY completed page
                page_no = target + 1
            if result.total_pages is None:
                result.stopped_reason = "page_count_unknown"  # never guess the end of the forum
                status = "failed"
                break
        result.last_page = last
        if result.stopped_reason == "completed" and result.page_errors:
            status = "completed"
    finally:
        with conn:
            conn.execute("UPDATE scrape_runs SET finished_at = ?, leaks_found = ?, leaks_new = ?, status = ?, error_log = ? WHERE id = ?",
                         (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                          result.threads_new + result.threads_duplicate, result.threads_new, status,
                          json.dumps({"thread_errors": result.thread_errors[:50], "page_errors": result.page_errors[:50]}), run_id))
    return result
