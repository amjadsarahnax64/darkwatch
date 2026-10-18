"""Live Monitor: one cycle = read the NEWEST list page (GET only), scan ALL of it for unknown source_post_ids, fetch only
the new threads, store them (origin 'live') and push them through the normal path (analysis, ...).

Gap catch-up: older pages are read only while the page just read holds NO known id (a bumped old thread or a sticky at the
top must not hide new threads below it, so the whole page is always scanned). Caps keep a cycle small after downtime:
at most LIVE_MAX_GAP_PAGES pages and LIVE_MAX_NEW_THREADS threads per cycle; what is left is picked up by the next cycles.
Idempotent: INSERT OR IGNORE + rowcount in dedup.store_thread, analysis only for leaks without one.
"""
from dataclasses import dataclass, field

from core import config, dedup
from core.block_detector import BlockedError
from core.request_budget import BudgetExhausted
from core.site_guard import RealSiteRefused

FATAL = (BlockedError, RealSiteRefused, BudgetExhausted)  # stop the whole monitor; never counted as an item failure


class MonitorStop(RuntimeError):
    """A kill flag / stop request appeared: stop everything at once."""


@dataclass
class CycleResult:
    fetched_pages: int = 0
    new_found: int = 0
    stored: int = 0
    duplicates: int = 0
    deferred: int = 0
    errors: list = field(default_factory=list)  # (source_post_id, exception class) - the cycle continues
    analysed: int = 0


def catch_up(fetch_items, key, is_known, max_pages):
    """Generic gap catch-up. fetch_items(page_no) -> list of items (newest first), empty/None = no such page.
    Returns (pages_fetched, new_items in newest-first order, de-duplicated)."""
    fetched, new, seen, page = 0, [], set(), 1
    while page <= max_pages:
        items = fetch_items(page)
        fetched += 1
        if not items:
            break
        unknown = [i for i in items if not is_known(key(i))]
        for item in unknown:
            if key(item) not in seen:
                seen.add(key(item))
                new.append(item)
        if len(unknown) < len(items):  # this page holds a known id: the gap is closed
            break
        page += 1
    return fetched, new


def run_cycle(conn, site_id, list_source, thread_source, *, max_new=None, max_pages=None, process_new=None, guard=lambda: None):
    """One live cycle. list_source(page_no) -> ListPage, thread_source(ThreadRow) -> ThreadData. `guard` is called before every
    request (it raises MonitorStop on a kill flag). FATAL errors propagate; a bad thread is recorded and skipped."""
    max_new = config.LIVE_MAX_NEW_THREADS if max_new is None else max_new
    max_pages = config.LIVE_MAX_GAP_PAGES if max_pages is None else max_pages
    result = CycleResult()

    def fetch_rows(page_no):
        guard()
        return list_source(page_no).threads

    def known(source_post_id):
        return conn.execute("SELECT 1 FROM raw_leaks WHERE source_post_id = ?", (source_post_id,)).fetchone() is not None

    result.fetched_pages, rows = catch_up(fetch_rows, lambda r: r.source_post_id, known, max_pages)
    result.new_found = len(rows)
    todo = list(reversed(rows))  # oldest first, so ids are stored in publication order
    result.deferred = max(0, len(todo) - max_new)
    new_ids = []
    for row in todo[:max_new]:
        guard()
        try:
            data = thread_source(row)
            data.views, data.replies = row.views, row.replies
            stored = dedup.store_thread(conn, site_id, data, origin="live")
        except FATAL:
            raise
        except MonitorStop:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad thread never stops the cycle
            result.errors.append((row.source_post_id, type(exc).__name__))
            continue
        if stored.status == "new":
            result.stored += 1
            new_ids.append(stored.leak_id)
        else:
            result.duplicates += 1
    if process_new is not None and new_ids:
        try:
            result.analysed = process_new(conn, new_ids) or 0
        except FATAL:
            raise
        except MonitorStop:
            raise
        except Exception as exc:  # noqa: BLE001 - the leaks stay stored; the next cycle analyses whatever is still un-analysed
            result.errors.append(("process_new", type(exc).__name__))
    return result
