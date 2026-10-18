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
from core.live_monitor import MonitorStop, adopt_row_identity
from core.request_budget import BudgetExhausted
from core.site_guard import RealSiteRefused

CHECKPOINT_KEY = "backfill_list_last_page"
FAILED_KEY = "backfill_failed_pages"
TOTAL_KEY = "backfill_total_pages"  # the page count seen on the last list page read (changes as the forum grows)
PER_PAGE_KEY = "backfill_threads_per_page"
MAX_TOP_PAGES = 10  # on a resume, the newest pages are re-walked while they hold only unknown threads
FAILED_THREADS_KEY = "backfill_failed_threads"
MAX_CONSECUTIVE_PAGE_FAILURES = 3
MAX_THREAD_ATTEMPTS = 3
FAILED_THREADS_CAP = 500
FATAL = (BlockedError, RealSiteRefused, BudgetExhausted, MonitorStop)  # these stop the whole run, never counted as an item failure


@dataclass
class BackfillResult:
    pages_visited: list = field(default_factory=list)
    threads_new: int = 0
    threads_duplicate: int = 0
    thread_errors: list = field(default_factory=list)  # (page, source_post_id, reason)
    page_errors: list = field(default_factory=list)  # (page, reason)
    last_page: int = 0
    total_pages: int | None = None
    attempted: set = field(default_factory=set)  # thread ids already tried in this run (never counted twice)
    page_known: int = 0  # rows of the page just processed that were already stored
    page_rows: int = 0  # rows on the page just processed
    stopped_reason: str = "completed"  # completed | max_pages | kill_switch | stop_requested | page_count_unknown | too_many_page_failures


def _killed():
    return (not config.ENABLE_BACKFILL) or config.is_killed("backfill")


def _failed_pages(conn):
    try:
        return sorted(set(json.loads(checkpoints.get(conn, FAILED_KEY, "[]"))))
    except ValueError:
        return []


def _failed_threads(conn):
    try:
        return list(json.loads(checkpoints.get(conn, FAILED_THREADS_KEY, "[]")))
    except ValueError:
        return []


def _remember_failed_thread(conn, row, page_no):
    items = [i for i in _failed_threads(conn) if i["id"] != row.source_post_id]
    previous = next((i for i in _failed_threads(conn) if i["id"] == row.source_post_id), None)
    items.append({"id": row.source_post_id, "tid": row.tid, "url": row.url, "title": row.title, "page": page_no,
                  "attempts": (previous["attempts"] if previous else 0) + 1})
    checkpoints.set(conn, FAILED_THREADS_KEY, json.dumps(items[-FAILED_THREADS_CAP:]))


def _retry_failed_threads(conn, site_id, thread_source, result, run_id):
    """Threads that failed in earlier runs get up to MAX_THREAD_ATTEMPTS tries in total."""
    from adapters.darkforums.list_scraper import ThreadRow
    for item in _failed_threads(conn):
        if item["attempts"] >= MAX_THREAD_ATTEMPTS or _killed():
            continue
        row = ThreadRow(item["id"], item["tid"], item["url"], item["title"])
        result.attempted.add(item["id"])
        try:
            data = adopt_row_identity(thread_source(row), row)
            if dedup.store_thread(conn, site_id, data, run_id, origin="backfill").status == "new":
                result.threads_new += 1
            checkpoints.set(conn, FAILED_THREADS_KEY, json.dumps([i for i in _failed_threads(conn) if i["id"] != item["id"]]))
        except FATAL:
            raise
        except Exception as exc:  # noqa: BLE001
            _remember_failed_thread(conn, row, item.get("page"))
            result.thread_errors.append((item.get("page"), item["id"], type(exc).__name__))


def _process_page(conn, site_id, page_no, list_source, thread_source, result, run_id, should_stop):
    """Fetch one list page and store its threads. Returns True if the page was processed completely."""
    listing = list_source(page_no)
    if listing.total_pages is not None:
        result.total_pages = listing.total_pages  # read from the site on EVERY page: the forum grows, never a constant
        checkpoints.set(conn, TOTAL_KEY, listing.total_pages)
    result.page_known, result.page_rows = 0, len(listing.threads)
    if listing.threads:
        checkpoints.set(conn, PER_PAGE_KEY, len(listing.threads))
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
            if row.source_post_id in result.attempted:
                continue  # already retried in this run
            if any(i["id"] == row.source_post_id and i["attempts"] >= MAX_THREAD_ATTEMPTS for i in _failed_threads(conn)):
                continue  # gave up on this thread (attempt cap); it stays listed in the checkpoint
            if conn.execute("SELECT 1 FROM raw_leaks WHERE source_post_id = ?", (row.source_post_id,)).fetchone():
                conn.execute("UPDATE leaks SET last_seen_at = ? WHERE site_id = ? AND external_id = ?",
                             (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), site_id, row.source_post_id))
                conn.commit()
                result.threads_duplicate += 1
                result.page_known += 1
                continue
            data = adopt_row_identity(thread_source(row), row)
            data.views, data.replies = row.views, row.replies
            stored = dedup.store_thread(conn, site_id, data, run_id, origin="backfill")
            if stored.status == "new":
                result.threads_new += 1
            else:
                result.threads_duplicate += 1
        except FATAL:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad thread never stops the batch
            result.thread_errors.append((page_no, row.source_post_id, type(exc).__name__))
            _remember_failed_thread(conn, row, page_no)  # retried by the next runs (max MAX_THREAD_ATTEMPTS)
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
        _retry_failed_threads(conn, site_id, thread_source, result, run_id)
        queue = _failed_pages(conn)  # pages that failed earlier are retried first
        if last > 0:
            queue = [1] + [p for p in queue if p != 1]  # resume: page 1 first = newest threads + current page count
        page_no = last + 1
        consecutive_failures = 0
        top_pages = {1} if last > 0 else set()  # pages of the "new leaks on top" walk of a resumed run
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
                break  # the end of the forum (also: a finished backfill resumed later)
            result.pages_visited.append(target)
            try:
                done = _process_page(conn, site_id, target, list_source, thread_source, result, run_id, should_stop)
            except FATAL as exc:
                status = "halted_block" if isinstance(exc, (BlockedError, RealSiteRefused)) else "failed"  # budget / stop request: not a block
                raise
            except Exception as exc:  # noqa: BLE001 - a failed page is recorded and retried by the next run
                result.page_errors.append((target, type(exc).__name__))
                consecutive_failures += 1
                failed = set(_failed_pages(conn)) | {target}
                checkpoints.set(conn, FAILED_KEY, json.dumps(sorted(failed)))
                if consecutive_failures >= MAX_CONSECUTIVE_PAGE_FAILURES or (not retry and result.total_pages is None):
                    # the site is down / logged out / the markup changed: stop instead of marching on blindly
                    result.stopped_reason = "too_many_page_failures"
                    status = "failed"
                    break
                if not retry:
                    last = max(last, target)
                    checkpoints.set(conn, CHECKPOINT_KEY, last)
                    page_no = target + 1
                continue
            consecutive_failures = 0
            if not done:
                break
            if target in top_pages and result.page_rows and result.page_known == 0 and target + 1 <= last and len(top_pages) < MAX_TOP_PAGES:
                # leaks that appeared since the last run shifted everything down: while the newest pages hold only threads we
                # have never seen, keep walking down until a page contains a known one (nothing new is skipped)
                top_pages.add(target + 1)
                queue.insert(0, target + 1)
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
