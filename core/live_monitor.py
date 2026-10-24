"""Live Monitor: one cycle = read the NEWEST list page (GET only), scan ALL of it for unknown source_post_ids, fetch only
the new threads, store them (origin 'live') and push them through the normal path (analysis, ...).

Gap catch-up: older pages are read only while the page just read holds NO known id (a bumped old thread or a sticky at the
top must not hide new threads below it, so the whole page is always scanned). Caps keep a cycle small after downtime:
at most LIVE_MAX_GAP_PAGES pages and LIVE_MAX_NEW_THREADS threads per cycle; what is left is picked up by the next cycles.
Idempotent: INSERT OR IGNORE + rowcount in dedup.store_thread, analysis only for leaks without one.
"""
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from core import checkpoints, config, dedup
from core.block_detector import BlockedError
from core.request_budget import BudgetExhausted
from core.site_guard import RealSiteRefused

FRONTIER_KEY = "live_gap_next_page"  # where an unfinished gap walk continues (0 = no open gap)


class MonitorDone(Exception):
    """The monitor finished its job on purpose (e.g. the pilot cap was reached): a clean end, no alert."""


class MonitorStop(RuntimeError):
    """A kill flag / stop request appeared: stop everything at once."""


class SessionExpired(Exception):
    """D-086 (B): the login session expired in the MIDDLE of a cycle - recognised by strict conditions (core/relogin.ExpiryProbe), never a block. Ends the cycle cleanly
    (the scheduler records a `session_expired` alert); it is not an item failure and it never writes BLOCKED.flag."""


class SessionLost(MonitorStop):
    """D-086: the session is gone and may not (or could not) be renewed (--allow-relogin exhausted, re-login refused / failed): the supervised session ends, loudly."""


class SessionTimeUp(MonitorStop):
    """D-083: the owner-set maximum duration of a supervised session is over. A stop like any other (it interrupts a running analysis cleanly), but not an alarm."""


FATAL = (BlockedError, RealSiteRefused, BudgetExhausted, SessionExpired)  # stop the whole monitor; never counted as an item failure


@dataclass
class CycleResult:
    fetched_pages: int = 0
    new_found: int = 0
    stored: int = 0
    duplicates: int = 0
    deferred: int = 0
    errors: list = field(default_factory=list)  # (source_post_id, exception class) - the cycle continues
    analysed: int = 0
    skipped_ids: list = field(default_factory=list)   # D-098 (watch): rows skipped by the tid guard (not fetched, not stored)

    @property
    def skipped_bumped(self):
        return len(self.skipped_ids)


def tid_of(source_post_id):
    """The numeric thread id of 't-123', else None."""
    match = re.fullmatch(r"t-(\d+)", str(source_post_id or ""))
    return int(match.group(1)) if match else None


def catch_up(fetch_items, key, is_known, max_pages, start_page=1, report=None):
    """Generic gap catch-up. fetch_items(page_no) -> list of items (newest first), empty/None = no such page.
    Walks from start_page; stops at the first page holding a known id, at an empty page, or after max_pages pages.
    Returns (pages_fetched, new_items in newest-first order, de-duplicated). `report` (a dict) receives
    report["open_at"] = the next page to read when the walk was cut by max_pages while every page was unknown (a gap that
    continues beyond the window), else None."""
    fetched, new, seen, page = 0, [], set(), start_page
    if report is not None:
        report["open_at"] = None
    while page < start_page + max_pages:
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
        if report is not None and page >= start_page + max_pages:
            report["open_at"] = page  # still all unknown at the end of the window: the gap goes on
    return fetched, new


def adopt_row_identity(data, row):
    """L1-01: the identity of a leak is the id of its LIST ROW (what `known()` and the catch-up compare). A thread page without a
    reply form / ?tid= produced `t-` and silently collided with every other such thread; a page id that differed from the row id made
    the row look unknown for ever (re-fetched every cycle). The row's id always wins."""
    data.source_post_id, data.tid = row.source_post_id, row.tid
    return data


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def mark_stale_runs(conn):
    """D-080: a live scrape run still `running` when a monitor starts belongs to a process that died (kill -9, power cut): the monitor lock guarantees
    that no other monitor is running now. Mark it failed with a note. Returns how many rows were changed. Never raises."""
    try:
        with conn:
            return conn.execute("UPDATE scrape_runs SET status = 'failed', finished_at = ?, error_log = ? WHERE mode = 'live' AND status = 'running'",
                                (_now(), json.dumps({"note": "stale: the monitor that started this run ended without closing it (killed or crashed)"}))).rowcount
    except sqlite3.Error:
        return 0


def run_cycle(conn, site_id, list_source, thread_source, **kw):
    """One live cycle, recorded in `scrape_runs` (mode 'live'): status `running` at the start, then - in a finally, also on a stop - `completed`,
    `halted_block` (a block / CAPTCHA) or `failed` (anything else, the reason in error_log). The new leaks carry this run's id in raw_leaks.scrape_run_id.
    D-080: only bookkeeping; no request path, guard, pacing or cap is touched."""
    with conn:
        run_id = conn.execute("INSERT INTO scrape_runs (site_id, mode, started_at, status) VALUES (?, 'live', ?, 'running')", (site_id, _now())).lastrowid
    status, note, result = "failed", {"note": "ended without a result"}, None
    try:
        baseline_key = kw.pop("baseline_key", None)
        if baseline_key:
            result = _baseline(conn, site_id, list_source, run_id=run_id, baseline_key=baseline_key, **kw)
        else:
            result = _run_cycle(conn, site_id, list_source, thread_source, run_id=run_id, **kw)
        status, note = "completed", {"errors": [list(e) for e in result.errors[:50]]}
        return result
    except BlockedError as exc:
        status, note = "halted_block", {"note": f"block detected ({type(exc).__name__})"}
        raise
    except BaseException as exc:  # noqa: BLE001 - MonitorStop / MonitorDone / KeyboardInterrupt / any error: the row is closed whatever happens
        status = "failed"
        note = {"note": f"{type(exc).__name__}: {str(exc)[:200]}"}
        raise
    finally:
        try:
            with conn:
                conn.execute("UPDATE scrape_runs SET finished_at = ?, leaks_found = ?, leaks_new = ?, status = ?, error_log = ? WHERE id = ?",
                             (_now(), getattr(result, "new_found", None), getattr(result, "stored", None), status, json.dumps(note), run_id))
        except sqlite3.Error:
            pass


def _baseline(conn, site_id, list_source, *, run_id=None, baseline_key, guard=lambda: None, max_ids=500, **_ignored):
    """D-092 `--watch`, FIRST cycle: read the newest list page and remember its rows as SEEN, without fetching a single thread and without storing anything (the later cycles store
    only what appears afterwards). One document read. An empty page is an error (never 'nothing to watch')."""
    guard()
    rows = list_source(1).threads
    if not rows:
        raise ValueError("list page 1 without any thread rows (markup changed / error page / empty answer)")
    if len(rows) < config.WATCH_MIN_BASELINE_ROWS:
        raise ValueError(f"watch baseline refused: only {len(rows)} rows on list page 1 (minimum {config.WATCH_MIN_BASELINE_ROWS}); a partial page would make old threads look new")
    ids = [r.source_post_id for r in rows][:max_ids]
    checkpoints.set(conn, baseline_key, json.dumps(ids))
    return CycleResult(fetched_pages=1, new_found=len(ids), stored=0)


def _run_cycle(conn, site_id, list_source, thread_source, *, max_new=None, max_pages=None, process_new=None, guard=lambda: None,
               newest_first=False, use_frontier=True, run_id=None, also_known=None, tid_floor=None, tid_retry=None):
    """The cycle itself. list_source(page_no) -> ListPage, thread_source(ThreadRow) -> ThreadData. `guard` is called before every
    request (it raises MonitorStop on a kill flag). FATAL errors propagate; a bad thread is recorded and skipped."""
    try:
        dedup.reconcile_links(conn)  # L4-02: links a killed process never enqueued (cheap: only unmarked leaks)
    except Exception:  # noqa: BLE001 - never stops the cycle
        pass
    max_new = config.LIVE_MAX_NEW_THREADS if max_new is None else max_new
    max_pages = config.LIVE_MAX_GAP_PAGES if max_pages is None else max_pages
    result = CycleResult()
    skipped = set()

    def fetch_rows(page_no):
        guard()
        threads = list_source(page_no).threads
        if page_no == 1 and not threads:
            raise ValueError("list page 1 without any thread rows (markup changed / error page / empty answer)")  # L5-02: never 'no news'
        return threads

    def known(source_post_id):
        if also_known and source_post_id in also_known:         # D-092 --watch: rows marked "seen" by the baseline cycle are not new
            return True
        if conn.execute("SELECT 1 FROM raw_leaks WHERE source_post_id = ?", (source_post_id,)).fetchone() is not None:
            return True
        if tid_retry and source_post_id in tid_retry:      # audit P1-H1: a NEW thread whose fetch failed earlier is retried, whatever the floor says (it was never stored)
            return False
        if tid_floor is not None:             # D-098 (watch) FAIL-SAFE tid guard: a row whose thread id is not above the highest known one (or has no readable id) is SKIPPED, never fetched
            tid = tid_of(source_post_id)
            if tid is None or tid <= tid_floor:
                skipped.add(source_post_id)
                return True
        return False

    report = {}
    result.fetched_pages, rows = catch_up(fetch_rows, lambda r: r.source_post_id, known, max_pages, report=report)
    # A gap longer than the window (long downtime): remember where it continues, so the following cycles walk on from there
    # instead of leaving a permanent hole between the old archive and the threads fetched so far.
    frontier = int(checkpoints.get(conn, FRONTIER_KEY, 0) or 0) if use_frontier else 0
    open_at = report.get("open_at")
    if frontier > 1:
        frontier_report = {}
        fetched_more, older = catch_up(fetch_rows, lambda r: r.source_post_id, known, max_pages, start_page=frontier, report=frontier_report)
        result.fetched_pages += fetched_more
        seen = {r.source_post_id for r in rows}
        rows = rows + [r for r in older if r.source_post_id not in seen]  # newest-first order is kept: the older ones come last
        open_at = frontier_report.get("open_at")
    if not use_frontier:
        pass  # the pilot never walks back: no gap bookkeeping
    elif open_at:
        checkpoints.set(conn, FRONTIER_KEY, open_at)
    elif frontier:
        checkpoints.set(conn, FRONTIER_KEY, 0)  # the gap is closed
    result.new_found = len(rows)
    result.skipped_ids = sorted(skipped)
    # normal: oldest first, so ids are stored in publication order; pilot: the NEWEST ones (rows are newest first), then oldest of those first
    todo = list(reversed(rows[:max_new])) if newest_first else list(reversed(rows))
    result.deferred = max(0, len(rows) - max_new)
    new_ids = []
    for row in (todo if newest_first else todo[:max_new]):
        guard()
        try:
            data = adopt_row_identity(thread_source(row), row)
            data.views, data.replies = row.views, row.replies
            stored = dedup.store_thread(conn, site_id, data, run_id, origin="live")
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
    if todo and result.errors and result.stored == 0 and result.duplicates == 0:
        raise RuntimeError(f"every thread fetch failed ({len(result.errors)} of {len(todo)}): site error / markup change")  # L5-02
    unanalysed = conn.execute("SELECT 1 FROM leaks l WHERE NOT EXISTS (SELECT 1 FROM leak_analysis a WHERE a.leak_id = l.id AND a.pass_type = 'preliminary') LIMIT 1").fetchone()
    if process_new is not None and (new_ids or unanalysed):  # leftovers of an interrupted cycle are picked up too
        try:
            result.analysed = process_new(conn, new_ids) or 0
        except FATAL:
            raise
        except MonitorStop:
            raise
        except Exception as exc:  # noqa: BLE001 - the leaks stay stored; the next cycle analyses whatever is still un-analysed
            result.errors.append(("process_new", type(exc).__name__))
    return result
