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
    stage2_ids: list = field(default_factory=list)    # D-103 (watch stage 2): never-seen rows BELOW the floor fetched because their start date is recent
    catchup_leak_ids: list = field(default_factory=list)   # D-103 (watch stage 1): leaks stored by the baseline catch-up
    catchup_failed: list = field(default_factory=list)     # stage 1 candidates whose fetch failed (kept OUT of the seen list so they are retried)
    overflow_deferred: list = field(default_factory=list)   # D-105: overflow rows still eligible but not fetched this cycle because the stage 2 cap (3) was used up
    stage1_stopped: str = ""                                  # D-107: stage 1 ended early at the first abnormal page ("t-123: ValueError")
    unfetched: list = field(default_factory=list)             # rows of the stage 1 plan not tried because it stopped
    catchup_overflow: list = field(default_factory=list)   # D-105: eligible rows beyond the stage 1 cap: NOT marked seen, stage 2 picks them up (3 per cycle)
    catchup_candidates: int = 0
    catchup_undated: int = 0                                # rows above the stored maximum without a readable start date: never fetched
    date_unreadable: list = field(default_factory=list)     # D-104: ids of rows a stage could not judge because the start date is missing / unreadable (NOT fetched, but visible)
    date_unreadable_samples: list = field(default_factory=list)   # up to 5 raw date texts of such rows (a date text is not sensitive; it shows a format change)

    @property
    def skipped_bumped(self):
        return len(self.skipped_ids)


def tid_of(source_post_id):
    """The numeric thread id of 't-123', else None."""
    match = re.fullmatch(r"t-(\d+)", str(source_post_id or ""))
    return int(match.group(1)) if match else None


def row_age_days(row, now=None):
    """Age in days of a list row from its start date (`ThreadRow.started_at`, 'YYYY-MM-DD HH:MM:SS' on the site's clock), or None when the date is missing / unreadable / more than a day in the future.
    The site clock offset is a few hours at most, irrelevant against a window of days."""
    text = str(getattr(row, "started_at", "") or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            when = datetime.strptime(text[:19] if fmt.endswith("%S") else text[:16] if fmt.endswith("%M") else text[:10], fmt)
            break
        except ValueError:
            continue
    else:
        return None
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    days = (now - when).total_seconds() / 86400.0
    return days if days >= -1.0 else None


def note_unreadable(result, row):
    if row.source_post_id not in result.date_unreadable:
        result.date_unreadable.append(row.source_post_id)
        text = "".join(c for c in str(getattr(row, "started_text", "") or "") if c.isprintable())[:40]      # raw page text: control characters never reach the summary
        if len(result.date_unreadable_samples) < 5:
            result.date_unreadable_samples.append(text or "(empty)")


def is_recent(row, max_age_days, now=None):
    age = row_age_days(row, now)
    return age is not None and age <= max_age_days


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


def _fetch_store(conn, site_id, rows, thread_source, guard, result, run_id, *, on_stored=None, on_attempt=None, pause=None, stop_on_error=False):
    """Fetch and store the given rows (one by one, a bad thread never stops the rest). Returns the new leak ids; fills result.stored / duplicates / errors.
    D-107: `on_stored(leak_id, row)` runs RIGHT AFTER each successful store (so a stop in the middle of the loop loses nothing); `on_attempt(done, row, ok)` after every attempt;
    `pause()` between two fetches (catch-up pacing); `stop_on_error`: the first non-fatal failure (bad / abnormal page, HTTP error, parse error) ends the loop and the rows not tried yet
    are returned in result.unfetched."""
    new_ids = []
    for n, row in enumerate(rows):
        if n and pause is not None:
            pause()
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
            if on_attempt is not None:
                on_attempt(n + 1, row, False)
            if stop_on_error:
                result.stage1_stopped = f"{row.source_post_id}: {type(exc).__name__}"
                result.unfetched = [r.source_post_id for r in rows[n + 1:]]
                break
            continue
        if stored.status == "new":
            result.stored += 1
            new_ids.append(stored.leak_id)
            if on_stored is not None:
                try:
                    on_stored(stored.leak_id, row)
                except Exception as exc:  # noqa: BLE001 - the leak IS stored; a failing record must not abort the cycle after it (the DB-computed summary still counts it)
                    result.errors.append((row.source_post_id, f"record:{type(exc).__name__}"))
        else:
            result.duplicates += 1
        if on_attempt is not None:
            on_attempt(n + 1, row, True)
    return new_ids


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
            result = _baseline(conn, site_id, list_source, run_id=run_id, baseline_key=baseline_key, thread_source=thread_source, **kw)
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
            stored_n = getattr(result, "stored", None)
            if stored_n is None:      # D-107: the cycle ended by an exception (block, kill, budget): count the rows it REALLY stored, not NULL
                stored_n = conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE scrape_run_id = ?", (run_id,)).fetchone()[0]
            with conn:
                conn.execute("UPDATE scrape_runs SET finished_at = ?, leaks_found = ?, leaks_new = ?, status = ?, error_log = ? WHERE id = ?",
                             (_now(), getattr(result, "new_found", None), stored_n, status, json.dumps(note), run_id))
        except sqlite3.Error:
            pass


def _list_rows(list_source, guard, pages):
    """Rows of list pages 1..pages (page 1 must have rows; a later empty page just ends the walk). Newest page first; a row seen twice is kept once."""
    rows, seen, first = [], set(), 0
    for n in range(1, max(1, int(pages or 1)) + 1):
        guard()
        got = list_source(n).threads
        if n == 1 and not got:
            raise ValueError("list page 1 without any thread rows (markup changed / error page / empty answer)")
        if not got:
            break
        if n == 1:
            first = len(got)
        for r in got:
            if r.source_post_id not in seen:
                seen.add(r.source_post_id)
                rows.append(r)
    return rows, first


def _baseline(conn, site_id, list_source, *, run_id=None, baseline_key, guard=lambda: None, max_ids=500, thread_source=None, process_new=None,
              catchup_max=0, catchup_age_days=None, stored_tid_max=0, now=None, catchup_key=None, pages=1, stage1_key=None, catchup_delay=(0, 0), sleeper=None, rng=None, clock=None, **_ignored):
    """D-092 `--watch`, FIRST cycle: read list page(s) 1..`pages` and remember their rows as SEEN. Without catch-up nothing else happens (no thread fetched, nothing stored).
    D-103/D-105 STAGE 1 (catchup_max > 0): up to `catchup_max` rows that are NOT stored and whose start date (from the row) is within `catchup_age_days` are fetched and stored (newest start
    date first; ties by thread id) and analysed like any new thread. There is NO condition on the thread id (D-105): a recent thread with an id below the highest stored one is exactly what a
    session that started late missed. A row without a readable start date is never fetched and is counted (date_unreadable). Rows that are eligible but beyond the cap are NOT marked seen
    (result.catchup_overflow): the later cycles pick them up through stage 2 (3 per cycle). A candidate whose fetch FAILED is also left out of the seen list (retry rule). Everything else is marked
    seen: fetched rows, rows that are too old, rows with an unreadable date. An empty page 1 is an error (never 'nothing to watch')."""
    guard()
    rows, first_page = _list_rows(list_source, guard, pages)
    if first_page < config.WATCH_MIN_BASELINE_ROWS:         # page 1 itself must be full: a short page 1 filled up by page 2 would still be a damaged page
        raise ValueError(f"watch baseline refused: only {first_page} rows on list page 1 (minimum {config.WATCH_MIN_BASELINE_ROWS}); a partial page would make old threads look new")
    result = CycleResult(fetched_pages=max(1, int(pages or 1)), new_found=min(len(rows), max_ids), stored=0)
    unseen = set()
    if catchup_max and thread_source is not None:
        age = config.WATCH_CATCHUP_MAX_AGE_DAYS if catchup_age_days is None else catchup_age_days
        stored_ids = {r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks")}
        candidates = []
        for row in rows:
            if row.source_post_id in stored_ids or tid_of(row.source_post_id) is None:
                continue
            days = row_age_days(row, now)
            if days is None:
                result.catchup_undated += 1
                note_unreadable(result, row)
                continue
            if days <= age:
                candidates.append((days, -tid_of(row.source_post_id), row))
        candidates.sort(key=lambda c: (c[0], c[1]))                      # newest start date first, then the higher thread id
        ordered = [c[2] for c in candidates]
        result.catchup_candidates = len(ordered)
        chosen, overflow = ordered[:int(catchup_max)], ordered[int(catchup_max):]
        result.catchup_overflow = [r.source_post_id for r in overflow]
        unseen.update(result.catchup_overflow)
        plan = list(reversed(chosen))                                      # oldest of the chosen first: ids are stored in publication order

        def save_progress(done):
            if stage1_key:
                checkpoints.set(conn, stage1_key, json.dumps({"planned": len(plan), "done": done, "stopped": result.stage1_stopped}))

        def record_stored(leak_id, row):            # D-107: the id is recorded the moment the leak is stored (a block / kill / budget stop inside the loop loses nothing)
            if catchup_key:
                try:
                    prior = json.loads(checkpoints.get(conn, catchup_key) or "[]")
                except ValueError:
                    prior = []
                checkpoints.set(conn, catchup_key, json.dumps(sorted(set(i for i in prior if isinstance(i, int)) | {leak_id})))

        def pause():
            lo, hi = catchup_delay
            if hi <= 0:
                return
            import random as _random
            import time as _time
            now_fn = clock or _time.monotonic
            end = now_fn() + (rng or _random.uniform)(lo, hi)
            while now_fn() < end:
                guard()          # a kill flag / stop request / time limit is honoured during the pause (0.5 s slices)
                (sleeper or _time.sleep)(min(0.5, max(0.0, end - now_fn())))
        save_progress(0)
        new_ids = _fetch_store(conn, site_id, plan, thread_source, guard, result, run_id, on_stored=record_stored, on_attempt=lambda n, row, ok: save_progress(n),
                               pause=pause, stop_on_error=True)
        result.catchup_leak_ids = list(new_ids)
        result.catchup_overflow = result.catchup_overflow + list(result.unfetched)      # rows not tried because stage 1 stopped stay UNSEEN for stage 2
        unseen.update(result.unfetched)
        failed = {e[0] for e in result.errors}
        result.catchup_failed = sorted(failed)
        unseen.update(failed)
        if process_new is not None and new_ids:
            try:
                result.analysed = process_new(conn, new_ids) or 0
            except FATAL:
                raise
            except MonitorStop:
                raise
            except Exception as exc:  # noqa: BLE001 - the leaks stay stored; the next cycle analyses whatever is still un-analysed
                result.errors.append(("process_new", type(exc).__name__))
    ids = [r.source_post_id for r in rows if r.source_post_id not in unseen][:max_ids]
    checkpoints.set(conn, baseline_key, json.dumps(ids))
    return result


def _run_cycle(conn, site_id, list_source, thread_source, *, max_new=None, max_pages=None, process_new=None, guard=lambda: None,
               newest_first=False, use_frontier=True, run_id=None, also_known=None, tid_floor=None, tid_retry=None, stage2_age_days=None, stage2_max=0, now=None, fixed_pages=None, overflow=None, tid_exhausted=None):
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
    rows_by_id, stage2, deferred = {}, [], set()

    def fetch_rows(page_no):
        guard()
        threads = list_source(page_no).threads
        for t in threads:
            rows_by_id.setdefault(t.source_post_id, t)
        if page_no == 1 and not threads:
            raise ValueError("list page 1 without any thread rows (markup changed / error page / empty answer)")  # L5-02: never 'no news'
        return threads

    def known(source_post_id):
        if also_known and source_post_id in also_known:         # D-092 --watch: rows marked "seen" by the baseline cycle are not new
            return True
        if conn.execute("SELECT 1 FROM raw_leaks WHERE source_post_id = ?", (source_post_id,)).fetchone() is not None:
            return True
        if tid_exhausted and source_post_id in tid_exhausted:      # audit M-1: 3 failed attempts are used up: given up for this session (not retried, not stage 2, not overflow)
            skipped.add(source_post_id)
            return True
        if tid_retry and source_post_id in tid_retry:      # audit P1-H1: a NEW thread whose fetch failed earlier is retried, whatever the floor says (it was never stored)
            return False
        if overflow and source_post_id in overflow and stage2_max:      # D-105: eligible rows the baseline did not fetch (cap overflow): ALWAYS judged by the stage 2 rule (recent + 3 per cycle), below the floor or not
            row = rows_by_id.get(source_post_id)
            if row_age_days(row, now) is None and row is not None:
                note_unreadable(result, row)
            if (source_post_id in stage2 or len(stage2) < stage2_max) and is_recent(row, config.WATCH_CATCHUP_MAX_AGE_DAYS if stage2_age_days is None else stage2_age_days, now):
                if source_post_id not in stage2:
                    stage2.append(source_post_id)
                return False
            if is_recent(row, config.WATCH_CATCHUP_MAX_AGE_DAYS if stage2_age_days is None else stage2_age_days, now):
                deferred.add(source_post_id)          # still eligible, only the per-cycle cap of 3 is used up: NOT a guard skip, it stays unseen and is judged again next cycle
                return True
            skipped.add(source_post_id)               # out of the window (or undated): skipped like any old row
            return True
        if tid_floor is not None:             # D-098 (watch) FAIL-SAFE tid guard: a row whose thread id is not above the highest known one (or has no readable id) is SKIPPED, never fetched
            tid = tid_of(source_post_id)
            if tid is None or tid <= tid_floor:
                if tid is not None and stage2_max and row_age_days(rows_by_id.get(source_post_id), now) is None and rows_by_id.get(source_post_id) is not None:
                    note_unreadable(result, rows_by_id[source_post_id])      # D-104: not judged, not fetched, but counted
                if (tid is not None and stage2_max and (source_post_id in stage2 or len(stage2) < stage2_max)
                        and is_recent(rows_by_id.get(source_post_id), config.WATCH_CATCHUP_MAX_AGE_DAYS if stage2_age_days is None else stage2_age_days, now)):
                    if source_post_id not in stage2:           # D-103 STAGE 2: never seen, not stored, below the floor, but STARTED recently: a missed new thread, not an old one bumped
                        stage2.append(source_post_id)
                    return False
                skipped.add(source_post_id)
                return True
        return False

    report = {}
    if fixed_pages and int(fixed_pages) > 1:      # D-105 (watch): read exactly `fixed_pages` list pages EVERY cycle (the generic walk stops at the first page that holds a known id)
        rows, seen_here = [], set()
        for n in range(1, int(fixed_pages) + 1):
            items = fetch_rows(n)
            result.fetched_pages += 1
            if not items:
                break
            for item in items:
                if item.source_post_id not in seen_here:
                    seen_here.add(item.source_post_id)
                    if not known(item.source_post_id):
                        rows.append(item)
    else:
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
    result.stage2_ids = sorted(stage2)
    result.overflow_deferred = sorted(deferred)
    # normal: oldest first, so ids are stored in publication order; pilot: the NEWEST ones (rows are newest first), then oldest of those first
    todo = list(reversed(rows[:max_new])) if newest_first else list(reversed(rows))
    result.deferred = max(0, len(rows) - max_new)
    new_ids = _fetch_store(conn, site_id, (todo if newest_first else todo[:max_new]), thread_source, guard, result, run_id)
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
