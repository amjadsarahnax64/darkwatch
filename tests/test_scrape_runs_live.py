"""D-080: every live cycle is a `scrape_runs` row (mode 'live'): running at the start, completed / failed / halted_block in a finally (also on a stop), the new
leaks carry its id, and a monitor that starts closes the rows a dead monitor left `running`. Fake sources + the real scheduler; no network."""
import json

import pytest

from adapters.darkforums.list_scraper import ListPage, ThreadRow
from adapters.darkforums.thread_scraper import ThreadData
from core import block_detector, db, dedup, live_monitor, rate_limiter
from core.live_monitor import MonitorStop


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "s.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield conn, dedup.ensure_site(conn), tmp_path
    conn.close()
    rate_limiter.configure(None)


class Site:
    def __init__(self, ids):
        self.ids = ids

    def list_source(self, n):
        return ListPage(threads=[ThreadRow(f"t-{i}", str(i), f"http://x/{i}", f"title {i}", views=1, replies=2) for i in self.ids] if n == 1 else [], current_page=n)

    def thread_source(self, row):
        return ThreadData(row.source_post_id, row.tid, row.url, row.title, body_text="body " + row.title)


def runs(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM scrape_runs ORDER BY id")]


def test_a_completed_cycle_writes_one_live_row_and_links_its_leaks(env):
    conn, site, _ = env
    s = Site([3, 2, 1])
    result = live_monitor.run_cycle(conn, site, s.list_source, s.thread_source)
    [row] = runs(conn)
    assert (row["mode"], row["status"], row["leaks_found"], row["leaks_new"]) == ("live", "completed", 3, result.stored == 3 and 3)
    assert row["started_at"] and row["finished_at"] and row["site_id"] == site
    assert [r[0] for r in conn.execute("SELECT DISTINCT scrape_run_id FROM raw_leaks")] == [row["id"]]
    live_monitor.run_cycle(conn, site, s.list_source, s.thread_source)                 # an idle cycle is a run too, with nothing new
    assert [r["leaks_new"] for r in runs(conn)] == [3, 0] and conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE scrape_run_id = ?", (runs(conn)[1]["id"],)).fetchone()[0] == 0


def test_a_stop_in_the_middle_closes_the_row_as_failed_with_the_reason(env):
    conn, site, _ = env
    s = Site([3, 2, 1])
    calls = []

    def guard():
        calls.append(1)
        if len(calls) == 4:                                  # after the list pages and the first thread
            raise MonitorStop("stop requested")
    with pytest.raises(MonitorStop):
        live_monitor.run_cycle(conn, site, s.list_source, s.thread_source, guard=guard)
    [row] = runs(conn)
    assert row["status"] == "failed" and row["finished_at"] and "MonitorStop" in json.loads(row["error_log"])["note"] and "stop requested" in row["error_log"]
    stored = conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0]
    assert 0 < stored < 3 and conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE scrape_run_id = ?", (row["id"],)).fetchone()[0] == stored     # what was stored is linked to the interrupted run


def test_a_block_closes_the_row_as_halted_block_and_an_error_as_failed(env):
    conn, site, _ = env
    s = Site([2, 1])

    def blocked(row):
        raise block_detector.BlockedError("captcha_or_human_check")
    with pytest.raises(block_detector.BlockedError):
        live_monitor.run_cycle(conn, site, s.list_source, blocked)

    def broken_list(n):
        raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        live_monitor.run_cycle(conn, site, broken_list, s.thread_source)
    assert [r["status"] for r in runs(conn)] == ["halted_block", "failed"]
    assert all(r["finished_at"] for r in runs(conn))


def test_a_monitor_that_starts_closes_the_rows_a_dead_one_left_running(env):
    from tests.test_monitor import make_monitor
    conn, site, tmp = env
    with conn:
        conn.execute("INSERT INTO scrape_runs (site_id, mode, started_at, status) VALUES (?, 'live', '2026-10-23 21:00:00', 'running')", (site,))
        conn.execute("INSERT INTO scrape_runs (site_id, mode, started_at, status) VALUES (?, 'backfill_list', '2026-10-23 21:00:00', 'running')", (site,))
    mon, clock, alerts = make_monitor(tmp, conn, lambda guard: {})
    mon.stop_requested = True
    mon.run(max_cycles=1)
    live, back = runs(conn)
    assert live["status"] == "failed" and "stale" in live["error_log"] and live["finished_at"]
    assert back["status"] == "running"                       # the backfill's rows are not this function's business


def test_running_rows_of_the_live_monitor_itself_are_not_touched_by_a_cycle(env):
    conn, site, _ = env
    s = Site([1])
    live_monitor.run_cycle(conn, site, s.list_source, s.thread_source)
    assert live_monitor.mark_stale_runs(conn) == 0           # nothing is `running` after a finished cycle
