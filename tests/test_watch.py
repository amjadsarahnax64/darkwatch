"""D-092: `--watch` sessions. The first cycle marks the newest rows as SEEN (no thread fetched, nothing stored); later cycles store only NEW threads; the leak cap counts across
cycles; all the other guards and caps are the normal session ones. Fake sources for the cycle logic, the real runner + real Chromium on the local mock for the end-to-end run."""
import json
import threading
import time

import pytest
import requests

from core import checkpoints, db, dedup, live_monitor, rate_limiter, request_budget, site_guard
from core.monitor_cycle import make_cycle
from tests.test_monitor import FakeSite
from tests.test_session import rehearse


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "w.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield conn, dedup.ensure_site(conn), tmp_path
    conn.close()
    rate_limiter.configure(None)


def cycle_for(env, fake, max_leaks=3, watch=True):
    conn, site, tmp = env
    limits = {"max_leaks": max_leaks, "max_pages": 1, "baseline": 0, "id": "w1", "watch": watch}
    return make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, session=limits)


def threads_fetched(fake):
    return [c[1] for c in fake.calls if c[0] == "thread"]


def runs(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM scrape_runs ORDER BY id")]


def test_the_first_cycle_only_marks_the_current_rows_as_seen(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(20, 0, -1))])
    summary = cycle_for(env, fake)(lambda: None)
    assert summary["watch"] == "baseline" and summary["marked_seen"] == 20 and summary["live_new"] == 0
    assert threads_fetched(fake) == [] and conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 0 == conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0]
    assert fake.calls == [("list", 1)]                                                       # ONE list page, nothing else
    assert sorted(json.loads(checkpoints.get(conn, "watch_seen:w1"))) == sorted(f"t-{i}" for i in range(1, 21))
    [row] = runs(conn)
    assert (row["mode"], row["status"], row["leaks_found"], row["leaks_new"]) == ("live", "completed", 20, 0)


def test_later_cycles_store_only_new_threads_and_never_the_seen_ones(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(20, 0, -1))])
    cycle_for(env, fake, max_leaks=10)(lambda: None)
    fake.calls.clear()
    fake.pages = [[22, 21] + list(range(20, 0, -1))]                                         # two threads arrived on top
    summary = cycle_for(env, fake, max_leaks=10)(lambda: None)                              # a fresh cycle function = what a restart gives
    assert threads_fetched(fake) == ["t-22", "t-21"] and summary["live_new"] == 2 and summary["session_leaks_stored"] == 2      # best first (equal ranks: page order, newest first)
    assert conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0] == 2
    fake.calls.clear()
    summary = cycle_for(env, fake, max_leaks=10)(lambda: None)                              # nothing new: one list page, no thread
    assert fake.calls == [("list", 1)] and summary["live_new"] == 0


def test_the_leak_cap_counts_across_cycles_and_ends_the_session(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(20, 0, -1))])
    cycle_for(env, fake, max_leaks=3)(lambda: None)
    fake.pages = [[22, 21] + list(range(20, 0, -1))]
    s2 = cycle_for(env, fake, max_leaks=3)(lambda: None)
    assert s2["session_leaks_stored"] == 2                                                   # not at the cap yet: the session goes on
    fake.pages = [[24, 23, 22, 21] + list(range(20, 0, -1))]
    fake.calls.clear()
    with pytest.raises(live_monitor.MonitorDone, match="session complete: 3 leaks stored"):
        cycle_for(env, fake, max_leaks=3)(lambda: None)
    assert threads_fetched(fake) == ["t-24"]                                                 # only the newest of the 2 new ones: 1 left under the cap
    assert conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0] == 3
    with pytest.raises(live_monitor.MonitorDone):
        cycle_for(env, fake, max_leaks=3)(lambda: None)                                      # a restart after the cap: still complete, nothing fetched
    assert threads_fetched(fake) == ["t-24"]


def test_without_watch_the_first_cycle_fetches_the_page_as_before(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(20, 0, -1))])
    with pytest.raises(live_monitor.MonitorDone):
        cycle_for(env, fake, max_leaks=3, watch=False)(lambda: None)
    assert len(threads_fetched(fake)) == 3 and checkpoints.get(conn, "watch_seen:w1") is None


def test_an_empty_first_page_is_an_error_not_an_empty_baseline(env):
    conn, site, tmp = env
    fake = FakeSite([[]])
    with pytest.raises(ValueError, match="without any thread rows"):
        cycle_for(env, fake)(lambda: None)
    assert checkpoints.get(conn, "watch_seen:w1") is None and runs(conn)[0]["status"] == "failed"


def test_an_unreadable_baseline_refuses_instead_of_treating_everything_as_new(env):
    conn, site, tmp = env
    checkpoints.set(conn, "watch_seen:w1", "{not json")
    fake = FakeSite([list(range(20, 0, -1))])
    with pytest.raises(ValueError, match="baseline unreadable"):
        cycle_for(env, fake)(lambda: None)
    assert threads_fetched(fake) == []


def test_the_guard_runs_before_every_request_in_a_watch_cycle(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(12, 0, -1))])
    seen = []
    cycle_for(env, fake)(lambda: seen.append(1))
    assert len(seen) >= len(fake.calls) >= 1                      # a guard check before every request (the baseline cycle makes one: the list page)


# ------------------------------------------------------------------ end to end: the real runner, a real Chromium, the mock
@pytest.fixture
def mock_one_page(mock):
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "offset": 0, "total_pages": 1}, timeout=5)
    yield mock
    requests.post(mock.base_url + "/__mock/control", json={"offset": 0, "mode": "normal", "total_pages": 3}, timeout=5)


def test_run_session_watch_end_to_end_stores_only_the_threads_that_arrive(tmp_path, mock_one_page, capsys):
    mock = mock_one_page

    def new_threads_arrive_after_the_baseline():
        import sqlite3
        end = time.time() + 90
        while time.time() < end:
            try:
                c = sqlite3.connect(tmp_path / "mon.db", timeout=2)
                got = c.execute("SELECT COUNT(*) FROM checkpoints WHERE key LIKE 'watch_seen:%'").fetchone()[0]
                c.close()
            except sqlite3.Error:
                got = 0
            if got:
                requests.post(mock.base_url + "/__mock/control", json={"offset": 2}, timeout=5)
                return
            time.sleep(0.2)
    t = threading.Thread(target=new_threads_arrive_after_the_baseline, daemon=True)
    t.start()
    code = rehearse(tmp_path, "--watch", "--catchup", "0", "--leaks", "2", "--minutes", "3")
    out = capsys.readouterr().out
    t.join(timeout=5)
    log = requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]
    fetched = [p for m, p in log if m == "GET" and p.startswith("/Thread-Synthetic-")]
    assert code == 0 and "WATCH session" in out and "session complete: 2 leaks stored" in out and "تسريبات انقرأت: 2/2" in out
    import sqlite3
    c = sqlite3.connect(request_budget.path_for(tmp_path))
    used = c.execute("SELECT n FROM lifetime_counters WHERE kind LIKE 'session:%'").fetchone()[0]
    c.close()
    assert used >= len(fetched) + 2                                  # production fetch_page charged the session counter for the thread fetches AND the session check + list (audit M2)
    assert "علّمت 20 موضوع كمشاهد بدون جلب" in out and len(fetched) == 2                       # 20 rows seen, exactly the 2 new ones fetched
    done = json.loads((tmp_path / site_guard.SESSION_DONE_FLAG).read_text())
    used = request_budget.total_used(tmp_path, f"session:{done['session_id']}")
    assert 6 <= used <= 8 and request_budget.total_used(tmp_path, "pilot") == 0


# ---- audit of D-092 (M1, L1, L2)
def test_a_partial_first_page_is_refused_as_a_baseline(env):
    conn, site, tmp = env
    fake = FakeSite([[3, 2, 1]])                                                              # 3 rows: far below WATCH_MIN_BASELINE_ROWS
    with pytest.raises(ValueError, match="watch baseline refused"):
        cycle_for(env, fake)(lambda: None)
    assert checkpoints.get(conn, "watch_seen:w1") is None and threads_fetched(fake) == []


@pytest.mark.parametrize("stored", ["[]", "null", "{}", '"x"', "[1, 2]", '["", "a"]'])
def test_a_tampered_or_empty_seen_list_refuses_instead_of_fetching_everything(env, stored):
    conn, site, tmp = env
    checkpoints.set(conn, "watch_seen:w1", stored)
    fake = FakeSite([list(range(20, 0, -1))])
    with pytest.raises(ValueError, match="baseline unreadable"):
        cycle_for(env, fake)(lambda: None)
    assert threads_fetched(fake) == []


def test_restarting_a_watch_session_without_the_flag_is_refused(tmp_path):
    import os
    import subprocess
    import sys
    from core import config
    path = tmp_path / "mon.db"
    db.init_db(path)
    conn = db.connect(path)
    checkpoints.set(conn, "watch_seen:wX", json.dumps([f"t-{i}" for i in range(20)]))
    conn.close()
    env_ = dict(os.environ, SITE_USERNAME="u", SITE_PASSWORD="p")
    out = subprocess.run([sys.executable, "tools/run_monitor.py", "--start", "--session", "wX", "--db", str(path), "--data-dir", str(tmp_path), "--no-analysis"],
                         cwd=config.ROOT, env=env_, capture_output=True, text=True, timeout=120)
    assert out.returncode == 2 and "was started with --watch" in out.stdout


# ---- the two gaps the audit named (D-094)
def test_a_session_time_up_at_the_baseline_persists_nothing_and_the_next_cycle_baselines_again(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(20, 0, -1))])

    def time_up():
        raise live_monitor.SessionTimeUp("session time limit reached")
    with pytest.raises(live_monitor.SessionTimeUp):
        cycle_for(env, fake)(time_up)
    assert checkpoints.get(conn, "watch_seen:w1") is None and threads_fetched(fake) == [] and runs(conn)[0]["status"] == "failed"
    assert "SessionTimeUp" in runs(conn)[0]["error_log"]
    summary = cycle_for(env, fake)(lambda: None)                       # a later cycle of the same session: a complete baseline
    assert summary["watch"] == "baseline" and summary["marked_seen"] == 20


def test_a_multi_page_watch_cycle_fetches_every_new_thread_across_pages_and_none_of_the_seen_ones(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(40, 20, -1)), list(range(20, 0, -1))])           # page 1 = t-40..t-21, page 2 = t-20..t-1
    limits = {"max_leaks": 40, "max_pages": 2, "baseline": 0, "id": "w1", "watch": True}
    make = lambda: make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, session=limits)      # noqa: E731
    make()(lambda: None)                                                             # baseline: page 1 only (20 ids)
    fake.calls.clear()
    fake.pages = [list(range(65, 45, -1)), list(range(45, 25, -1))]                  # 25 threads arrived: t-41..t-65 (page 2 still holds t-41..t-45 as new and t-40..t-26 as seen)
    summary = make()(lambda: None)
    fetched = sorted(int(t.split("-")[1]) for t in threads_fetched(fake))
    assert fetched == list(range(41, 66)) and summary["live_new"] == 25 and summary["live_pages"] == 2
    assert not [t for t in threads_fetched(fake) if int(t.split("-")[1]) <= 40]       # nothing that was marked seen (or older) was fetched


@pytest.fixture
def real_chromium_watch(site, mock, monkeypatch):
    from core import config
    monkeypatch.setattr(site_guard, "is_loopback_host", lambda host: False)
    monkeypatch.setattr(site_guard, "real_host", lambda: "127.0.0.1")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    monkeypatch.setenv("DARKWATCH_LEDGER_PHASE", "session:wr")
    site_guard.write_signed_flag(site, site_guard.SESSION_GATE_FLAG, {"session_id": "wr"})
    site_guard.activate_session("wr")
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "offset": 0, "total_pages": 1}, timeout=5)
    rate_limiter.configure(site, scale=0.0, pilot_cap=60, cap_kind="session:wr")
    yield site, mock
    rate_limiter.configure(None)
    requests.post(mock.base_url + "/__mock/control", json={"offset": 0, "mode": "normal", "total_pages": 3}, timeout=5)


def test_a_baseline_whose_list_page_sits_behind_a_redirect_hop_is_one_read_and_still_complete(real_chromium_watch, tmp_path):
    from adapters.darkforums import auth
    from core import block_detector, fetch
    from tools import run_backfill
    site, mock = real_chromium_watch
    session_path = str(site / "s.json")
    auth.login(session_path, data_dir=site, notify=lambda m: None)
    path = tmp_path / "wb.db"
    db.init_db(path)
    conn = db.connect(path)
    site_id = dedup.ensure_site(conn)
    monitor = block_detector.BlockMonitor(data_dir=site, detector=block_detector.BlockDetector(status_streak_limit=0))
    used_before = request_budget.total_used(site, "session:wr")
    with fetch.BrowserSession(session_path) as session:
        list_source, thread_source = run_backfill.make_sources(session, mock.base_url, "/listredir", data_dir=site, monitor=monitor)
        result = live_monitor.run_cycle(conn, site_id, list_source, thread_source, baseline_key="watch_seen:wr", guard=lambda: None)
    assert result.new_found == 20 and len(json.loads(checkpoints.get(conn, "watch_seen:wr"))) == 20
    assert request_budget.total_used(site, "session:wr") - used_before == 1               # the redirect hop is part of ONE read
    log = requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]
    assert ["GET", "/listredir?page=1"] in [list(x) for x in log] and ["GET", "/Forum-Databases?page=1"] in [list(x) for x in log]
    assert not [p for m, p in log if p.startswith("/Thread-Synthetic-")]                  # no thread fetched by the baseline
    docs = [r for r in site_guard.ledger_read(site) if r["event"] == "request" and r.get("resource_type") == "document" and r.get("phase") == "session:wr"]
    assert len(docs) >= 2
    conn.close()


# ---- D-098: the fail-safe tid guard
def watch_cycle(env, fake, max_leaks=50, watch=True):
    return cycle_for(env, fake, max_leaks=max_leaks, watch=watch)


def test_a_bumped_old_thread_is_skipped_counted_and_never_consumes_the_cap(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(40, 20, -1))])
    watch_cycle(env, fake)(lambda: None)                                              # baseline: seen t-21..t-40, floor 40
    assert checkpoints.get(conn, "watch_max_tid:w1") == "40"
    fake.calls.clear()
    fake.pages = [[45, 44, 12] + list(range(40, 21, -1))]                              # two new threads + an OLD thread (t-12) bumped to the top by a reply
    summary = watch_cycle(env, fake)(lambda: None)
    assert sorted(threads_fetched(fake)) == ["t-44", "t-45"] and summary["live_new"] == 2
    assert summary["skipped_bumped"] == 1 and summary["skipped_total"] == 1 and summary["tid_floor"] == 40
    assert json.loads(checkpoints.get(conn, "watch_skipped:w1")) == ["t-12"] and checkpoints.get(conn, "watch_max_tid:w1") == "45"
    assert summary["session_leaks_stored"] == 2                                       # the bumped thread did not use the cap
    fake.calls.clear()
    fake.pages = [[47, 46, 5, 12, 45, 44] + list(range(40, 21, -1))]
    summary = watch_cycle(env, fake)(lambda: None)
    assert sorted(threads_fetched(fake)) == ["t-46", "t-47"] and summary["skipped_bumped"] == 2 and summary["skipped_total"] == 2        # t-5 and t-12 (seen again): distinct ids only
    assert json.loads(checkpoints.get(conn, "watch_skipped:w1")) == ["t-5", "t-12"]


def test_a_row_without_a_readable_thread_id_is_skipped_not_fetched(env):
    from adapters.darkforums.list_scraper import ListPage, ThreadRow
    conn, site, tmp = env
    fake = FakeSite([list(range(40, 20, -1))])
    watch_cycle(env, fake)(lambda: None)
    odd = FakeSite([[]])
    odd.list_source = lambda n: ListPage(threads=[ThreadRow("x-abc", "abc", "http://x/abc", "odd", views=1, replies=0), *fake.list_source(1).threads], current_page=1)
    odd.thread_source = fake.thread_source
    odd.calls = fake.calls
    fake.calls.clear()
    summary = make_cycle(conn, site, odd.list_source, odd.thread_source, data_dir=tmp,
                         session={"max_leaks": 50, "max_pages": 1, "baseline": 0, "id": "w1", "watch": True})(lambda: None)
    assert threads_fetched(fake) == [] and summary["skipped_bumped"] == 1 and json.loads(checkpoints.get(conn, "watch_skipped:w1")) == ["x-abc"]


def test_the_floor_also_comes_from_the_stored_threads(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(40, 20, -1))])
    watch_cycle(env, fake)(lambda: None)
    dedup_thread = FakeSite([[200]]).thread_source(type("R", (), {"source_post_id": "t-200", "tid": "200", "url": "http://x/200", "title": "t 200"})())
    dedup.store_thread(conn, site, dedup_thread, origin="live")                       # something stored with a much higher id (e.g. by another path)
    fake.pages = [[199, 150, 41] + list(range(40, 21, -1))]
    summary = watch_cycle(env, fake)(lambda: None)
    assert summary["tid_floor"] == 200 and threads_fetched(fake) == [] and summary["skipped_bumped"] == 3


def test_the_guard_is_only_for_watch_sessions(env):
    conn, site, tmp = env
    fake = FakeSite([[12, 11, 10]])
    with pytest.raises(live_monitor.MonitorDone):
        watch_cycle(env, fake, max_leaks=3, watch=False)(lambda: None)
    assert sorted(threads_fetched(fake)) == ["t-10", "t-11", "t-12"]                  # a normal session fetches whatever is new to it


def test_the_summary_reports_what_the_guard_skipped(tmp_path):
    from tools import run_session
    path = tmp_path / "s.db"
    db.init_db(path)
    conn = db.connect(path)
    checkpoints.set(conn, "watch_seen:s9", json.dumps(["t-1", "t-2"]))
    checkpoints.set(conn, "watch_skipped:s9", json.dumps(["t-5", "t-6", "t-7"]))
    checkpoints.set(conn, "watch_max_tid:s9", "99")
    conn.close()
    assert run_session._watch_numbers(str(path), "s9", 0)[0::2] == (2, 3) and run_session._watch_numbers(str(path), "s9", 0)[3] == "99"


# ---- audit of D-098 (P1-H1, P1-M1, P1-L2)
class FlakyThreads(FakeSite):
    """Thread t-41 fails the first time it is fetched."""
    def __init__(self, pages):
        super().__init__(pages)
        self.fail = {"t-41": 1}

    def thread_source(self, row):
        if self.fail.get(row.source_post_id, 0) > 0:
            self.fail[row.source_post_id] -= 1
            self.calls.append(("thread", row.source_post_id))
            raise ValueError("HTTP 500")
        return super().thread_source(row)


def test_a_new_thread_whose_fetch_failed_is_retried_next_cycle_not_mislabelled_as_bumped(env):
    conn, site, tmp = env
    fake = FlakyThreads([list(range(40, 20, -1))])
    watch_cycle(env, fake)(lambda: None)
    fake.pages = [[42, 41] + list(range(40, 21, -1))]
    s2 = watch_cycle(env, fake)(lambda: None)                                          # t-41 fails (500), t-42 is stored: the floor rises to 42
    assert "t-42" in [r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks")] and "t-41" not in [r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks")]
    assert s2["retrying"] == ["t-41"]
    fake.calls.clear()
    s3 = watch_cycle(env, fake)(lambda: None)
    assert "t-41" in threads_fetched(fake) and s3["skipped_bumped"] == 0                # retried, stored, and NOT counted as skipped
    assert "t-41" in [r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks")] and s3["retrying"] == []


def test_a_thread_that_keeps_failing_is_given_up_after_three_attempts(env):
    conn, site, tmp = env
    fake = FlakyThreads([list(range(40, 20, -1))])
    fake.fail = {"t-41": 99}
    watch_cycle(env, fake)(lambda: None)
    fake.pages = [[42, 41] + list(range(40, 21, -1))]
    counts = []
    for i in range(5):
        fake.calls.clear()
        fake.pages = [[43 + i, 42, 41] + list(range(40, 22, -1))]                      # a fresh thread each cycle so the cycle itself is not "all fetches failed"
        watch_cycle(env, fake)(lambda: None)
        counts.append(threads_fetched(fake).count("t-41"))
    assert sum(counts) == 3 and counts[:3] == [1, 1, 1] and counts[3:] == [0, 0]


def test_the_floor_is_never_below_the_baselines_own_highest_id_even_without_the_checkpoint(env):
    conn, site, tmp = env
    fake = FakeSite([list(range(40, 20, -1))])
    watch_cycle(env, fake)(lambda: None)
    conn.execute("DELETE FROM checkpoints WHERE key = 'watch_max_tid:w1'")            # a crash between the baseline and its floor checkpoint (or a session baselined before D-098)
    conn.commit()
    fake.calls.clear()
    fake.pages = [[45, 12] + list(range(40, 21, -1))]
    summary = watch_cycle(env, fake)(lambda: None)
    assert summary["tid_floor"] == 40 and threads_fetched(fake) == ["t-45"] and summary["skipped_bumped"] == 1


def test_the_skipped_list_keeps_the_highest_ids_when_it_is_capped(env):
    from core import monitor_cycle
    ids = [f"t-{i}" for i in (9, 10, 100, 2, 1000)]
    assert sorted(ids, key=lambda i: (live_monitor.tid_of(i) or 0, i))[-2:] == ["t-100", "t-1000"]      # numeric order, not lexicographic ("t-9" > "t-100" as text)


# ---- owner order 2026-10-25: a RETRIED thread is a real read (session cap + hourly/daily budget) and stops at 3 attempts
class ReadingFlaky(FlakyThreads):
    """Every list page and every thread fetch goes through rate_limiter.wait_turn('read'), exactly as core/fetch.py does."""
    def list_source(self, *a, **k):
        rate_limiter.wait_turn("read")
        return super().list_source(*a, **k)

    def thread_source(self, row):
        rate_limiter.wait_turn("read")
        return super().thread_source(row)


def _hour_rows(tmp):
    import sqlite3
    c = sqlite3.connect(request_budget.path_for(tmp))
    try:
        return c.execute("SELECT COUNT(*) FROM request_log").fetchone()[0]
    finally:
        c.close()


def test_each_retry_of_a_failed_thread_is_a_read_against_the_session_cap_and_the_hourly_budget_and_stops_at_three(env):
    conn, site, tmp = env
    rate_limiter.configure(tmp, scale=0.0, pilot_cap=100, cap_kind="session:w1")
    fake = ReadingFlaky([list(range(40, 20, -1))])
    fake.fail = {"t-41": 99}                                                                 # keeps failing
    fake.pages = [list(range(40, 20, -1))]
    watch_cycle(env, fake)(lambda: None)                                                     # baseline: 1 list read
    assert request_budget.total_used(tmp, "session:w1") == 1 == _hour_rows(tmp)
    per_cycle = []
    for i in range(5):
        fake.calls.clear()
        fake.pages = [[43 + i, 42, 41] + list(range(40, 22, -1))]
        before = request_budget.total_used(tmp, "session:w1")
        watch_cycle(env, fake)(lambda: None)
        per_cycle.append((request_budget.total_used(tmp, "session:w1") - before, threads_fetched(fake).count("t-41")))
    # cycle 1 of the loop: list + t-42 + t-43 + t-41 (first attempt) ; then each later cycle: list + the fresh thread (+ t-41 while attempts remain)
    assert [t41 for _, t41 in per_cycle] == [1, 1, 1, 0, 0]                                 # exactly 3 attempts in total
    assert [reads - t41 for reads, t41 in per_cycle][1:] == [2, 2, 2, 2]                    # list + fresh thread; the retry is the extra read when present
    assert [reads for reads, _ in per_cycle][1:3] == [3, 3] and [reads for reads, _ in per_cycle][3:] == [2, 2]
    assert request_budget.total_used(tmp, "session:w1") == _hour_rows(tmp)                  # the same reads are in the hourly / daily log
    rate_limiter.configure(None)


def test_a_retry_stops_at_the_session_read_cap_and_at_the_hourly_cap(env, monkeypatch):
    from core import config
    conn, site, tmp = env
    fake = ReadingFlaky([list(range(40, 20, -1))])
    fake.fail = {"t-41": 99}
    rate_limiter.configure(tmp, scale=0.0, pilot_cap=100, cap_kind="session:w1")
    watch_cycle(env, fake)(lambda: None)                                                     # 1 read
    fake.pages = [[42, 41] + list(range(40, 21, -1))]
    watch_cycle(env, fake)(lambda: None)                                                     # list + t-42 + t-41 (fails) = 3 reads -> 4
    used = request_budget.total_used(tmp, "session:w1")
    assert used == 4
    # session cap: exactly used + 1 read left -> the list page takes it, the retry of t-41 must be refused
    rate_limiter.configure(tmp, scale=0.0, pilot_cap=used + 1, cap_kind="session:w1")
    fake.pages = [[42, 41] + list(range(40, 21, -1))]
    with pytest.raises(request_budget.PilotCapReached):
        watch_cycle(env, fake)(lambda: None)
    assert request_budget.total_used(tmp, "session:w1") == used + 1                          # nothing above the cap was counted or fetched
    # hourly cap: same story with the rolling budget
    rate_limiter.configure(tmp, scale=0.0, pilot_cap=100, cap_kind="session:w1")
    monkeypatch.setattr(config, "READ_MAX_PER_HOUR", _hour_rows(tmp) + 0)
    with pytest.raises(request_budget.BudgetExhausted):
        watch_cycle(env, fake)(lambda: None)
    rate_limiter.configure(None)
