"""Phase 12: Live Monitor, scheduler, request budget. Mock server and synthetic data only; no real site, no proxy, no Discord."""
import json
import os
import random
import signal
import sqlite3
import subprocess
import sys
import threading
import time

import pytest
import requests

from adapters.darkforums.list_scraper import ListPage, ThreadRow
from adapters.darkforums.thread_scraper import ThreadData
from core import block_detector, checkpoints, config, db, dedup, live_monitor, rate_limiter, request_budget, scheduler
from core.live_monitor import MonitorStop


# ---------------------------------------------------------------- catch-up (the acceptance vectors + more) -----------------
def ids_catch_up(pages, known, max_pages=5):
    known = set(known)
    return live_monitor.catch_up(lambda n: pages[n - 1] if n <= len(pages) else [], key=lambda i: i, is_known=lambda i: i in known, max_pages=max_pages)


PAGES = [["10", "9", "8"], ["7", "6", "5"], ["4", "3", "2"]]


def test_catch_up_steady_state_reads_one_page():
    assert ids_catch_up(PAGES, "10 9 8 7 6 5 4 3 2".split()) == (1, [])


def test_catch_up_walks_back_only_until_a_page_with_a_known_id():
    fetched, new = ids_catch_up(PAGES, ["6", "5", "4", "3", "2"])
    assert fetched == 2 and sorted(new) == ["10", "7", "8", "9"]


def test_a_bumped_old_thread_does_not_hide_new_ones_below_it():
    fetched, new = ids_catch_up([["5", "10", "9"], ["8", "7", "6"]], ["5", "9", "8", "7", "6"])
    assert fetched == 1 and new == ["10"]


def test_gap_walk_is_capped_and_duplicates_are_removed():
    pages = [[f"p{p}-{i}" for i in range(3)] for p in range(1, 9)]
    fetched, new = ids_catch_up(pages, [], max_pages=5)
    assert fetched == 5 and len(new) == 15
    fetched, new = ids_catch_up([["a", "b"], ["b", "c"]], [], max_pages=5)
    assert new == ["a", "b", "c"]


# ---------------------------------------------------------------- one live cycle on fake sources ------------------------------
@pytest.fixture
def env(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield conn, dedup.ensure_site(conn), tmp_path
    conn.close()
    rate_limiter.configure(None)


class FakeSite:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def list_source(self, n):
        self.calls.append(("list", n))
        ids = self.pages[n - 1] if n <= len(self.pages) else []
        return ListPage(threads=[ThreadRow(f"t-{i}", str(i), f"http://x/{i}", f"title {i}", views=1, replies=2) for i in ids], current_page=n)

    def thread_source(self, row):
        self.calls.append(("thread", row.source_post_id))
        if getattr(self, "bad", None) == row.source_post_id:
            raise ValueError("broken thread")
        return ThreadData(row.source_post_id, row.tid, row.url, row.title, body_text="body " + row.title)


def test_cycle_stores_new_threads_as_live_and_the_second_cycle_is_idle(env):
    conn, site, _ = env
    fake = FakeSite([[3, 2, 1]])
    first = live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source)
    assert (first.fetched_pages, first.stored) == (2, 3)  # an empty database has no known id to stop at: it walks back until the (empty) page 2
    assert conn.execute("SELECT DISTINCT origin FROM leaks").fetchall()[0][0] == "live"
    assert [c for c in fake.calls if c[0] == "thread"] == [("thread", "t-1"), ("thread", "t-2"), ("thread", "t-3")]  # oldest first
    fake.calls.clear()
    second = live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source)
    assert (second.fetched_pages, second.stored, second.new_found) == (1, 0, 0) and fake.calls == [("list", 1)]  # one request, nothing else


def test_cycle_after_a_gap_catches_up_without_re_reading_the_archive(env):
    conn, site, _ = env
    fake = FakeSite([[3, 2, 1]])
    live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source)
    fake.pages = [[9, 8, 7], [6, 5, 4], [3, 2, 1]]  # six threads arrived while we were off
    fake.calls.clear()
    result = live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source)
    assert result.fetched_pages == 3 and result.stored == 6  # pages 1-2 fully new, page 3 holds known ids
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == 9


def test_caps_defer_the_rest_and_one_bad_thread_never_stops_the_cycle(env):
    conn, site, _ = env
    fake = FakeSite([list(range(10, 0, -1))])
    fake.bad = "t-3"  # oldest first: t-1..t-4 are this cycle's four, t-3 is broken
    result = live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, max_new=4)
    assert (result.new_found, result.deferred, result.stored) == (10, 6, 3) and result.errors == [("t-3", "ValueError")]
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == 3
    fake.bad = None
    again = live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, max_new=4)  # the next cycle continues with the rest
    assert again.stored == 4 and again.deferred == 3


def test_fatal_errors_propagate_and_the_guard_runs_before_every_request(env):
    conn, site, _ = env
    fake = FakeSite([[2, 1]])
    seen = []
    live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, guard=lambda: seen.append(1))
    assert len(seen) == len(fake.calls) == 4  # 2 list pages (empty database) + 2 threads, a guard check before each request
    for exc in (block_detector.BlockedError("captcha"), request_budget.BudgetExhausted("hour", 10)):
        def boom(row, exc=exc):
            raise exc
        fresh = FakeSite([[102, 101]])
        with pytest.raises(type(exc)):
            live_monitor.run_cycle(conn, site, fresh.list_source, boom)

    def stopping():
        raise MonitorStop("KILL_LIVE.flag exists")
    with pytest.raises(MonitorStop):
        live_monitor.run_cycle(conn, site, FakeSite([[201]]).list_source, fake.thread_source, guard=stopping)


def test_process_new_runs_for_new_and_for_left_over_unanalysed_leaks_and_then_stays_idle(env):
    conn, site, _ = env
    got = []

    def analyse(c, ids):
        got.append(list(ids))
        for (lid,) in c.execute("SELECT id FROM leaks l WHERE NOT EXISTS (SELECT 1 FROM leak_analysis a WHERE a.leak_id = l.id)").fetchall():
            c.execute("INSERT INTO leak_analysis (leak_id, pass_type, geo_classification, palestine_confidence) VALUES (?, 'preliminary', 'not_applicable', 0)", (lid,))
        c.commit()
        return len(ids)
    fake = FakeSite([[2, 1]])
    live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, process_new=analyse)
    live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, process_new=analyse)
    assert len(got) == 1 and len(got[0]) == 2  # nothing new and nothing left over: the idle cycle does not call it
    # a cycle that was killed between store and analysis leaves an un-analysed leak: the next cycle finishes it even with nothing new
    conn.execute("INSERT INTO leaks (site_id, external_id, title) VALUES (?, 't-99', 'left over')", (site,))
    conn.commit()
    live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, process_new=analyse)
    assert len(got) == 2 and got[1] == []


# ---------------------------------------------------------------- request budget -------------------------------------------
def test_budget_caps_per_hour_and_per_day_and_is_persisted(tmp_path):
    clock = [1000.0]
    for _ in range(3):
        request_budget.charge(tmp_path, hour_cap=3, day_cap=5, now=lambda: clock[0])
    with pytest.raises(request_budget.BudgetExhausted) as err:
        request_budget.charge(tmp_path, hour_cap=3, day_cap=5, now=lambda: clock[0])
    assert err.value.which == "hour" and err.value.retry_after > 3000
    assert request_budget.usage(tmp_path, now=lambda: clock[0]) == (3, 3)  # the refused request was NOT counted
    clock[0] += 3601  # the hour window rolled
    request_budget.charge(tmp_path, hour_cap=3, day_cap=5, now=lambda: clock[0])
    request_budget.charge(tmp_path, hour_cap=3, day_cap=5, now=lambda: clock[0])
    with pytest.raises(request_budget.BudgetExhausted) as err:
        request_budget.charge(tmp_path, hour_cap=3, day_cap=5, now=lambda: clock[0])
    assert err.value.which == "day"
    # a "new process" (fresh connection) sees the same counts: a restart cannot reset the budget
    assert request_budget.usage(tmp_path, now=lambda: clock[0])[1] == 5


def test_the_limiter_charges_every_read_and_a_spent_budget_stops_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "READ_MAX_PER_HOUR", 4)
    rate_limiter.configure(tmp_path, scale=0.0)
    try:
        for _ in range(4):
            rate_limiter.wait_turn("read", sleep=lambda s: None)
        with pytest.raises(request_budget.BudgetExhausted):
            rate_limiter.wait_turn("read", sleep=lambda s: None)
        rate_limiter.wait_turn("reply", sleep=lambda s: None)  # replies have their own caps (decision 18), not this read budget
    finally:
        rate_limiter.configure(None)


# ---------------------------------------------------------------- scheduler (fake clock) -----------------------------------
class Clock:
    def __init__(self, start=1_800_000_000.0):
        self.now, self.slept = start, []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def make_monitor(tmp_path, conn, cycle, clock=None, **kw):
    clock = clock or Clock()
    alerts = []
    kw.setdefault("rng", random.Random(5))
    mon = scheduler.Monitor(tmp_path, conn, cycle, clock=clock.time, sleep=clock.sleep, notify=alerts.append, **kw)
    return mon, clock, alerts


def test_intervals_are_jittered_within_20_percent():
    rng = random.Random(1)
    delays = [scheduler.next_delay(rng) for _ in range(500)]
    assert min(delays) >= 1440 and max(delays) <= 2160 and len(set(round(d) for d in delays)) > 100


def test_first_cycle_after_a_fresh_start_is_delayed_randomly_up_to_5_minutes(env):
    conn, _, tmp = env
    calls = []
    mon, clock, _ = make_monitor(tmp, conn, lambda guard: calls.append(clock.now) or {}, rng=random.Random(3))
    start = clock.now
    mon.run(max_cycles=1)
    assert len(calls) == 1 and 0 <= calls[0] - start <= config.MONITOR_RESTART_DELAY_MAX


def test_restart_after_a_long_gap_runs_ONE_cycle_not_a_burst(env):
    conn, _, tmp = env
    checkpoints.set(conn, "monitor_next_cycle_at", f"{1_800_000_000 - 10 * 86400:.0f}")  # it should have run ten days ago
    calls = []
    mon, clock, _ = make_monitor(tmp, conn, lambda guard: calls.append(clock.now) or {}, rng=random.Random(2))
    mon.run(max_cycles=2)
    assert len(calls) == 2
    assert calls[0] - 1_800_000_000 <= config.MONITOR_RESTART_DELAY_MAX  # the first one soon after the start
    assert calls[1] - calls[0] >= config.LIVE_INTERVAL_SECONDS * 0.8  # the next one a full (jittered) interval later: no catching up


def test_clock_jumping_backwards_or_far_forward_is_sanitised(env):
    conn, _, tmp = env
    now = 1_800_000_000.0
    rng = random.Random(4)
    assert now <= scheduler.sanitize_next(now + 5 * 365 * 86400, now, rng) <= now + 2200  # clock was set back: a normal interval, not years
    assert now < scheduler.sanitize_next(now - 5, now, rng) <= now + config.MONITOR_RESTART_DELAY_MAX
    keep = now + 900
    assert scheduler.sanitize_next(keep, now, rng) == keep  # a sensible future time is kept (restart soon after a short stop)
    checkpoints.set(conn, "monitor_next_cycle_at", f"{now + 5 * 365 * 86400:.0f}")
    calls = []
    mon, clock, _ = make_monitor(tmp, conn, lambda guard: calls.append(clock.now) or {}, clock=Clock(now))
    mon.run(max_cycles=1)
    assert calls and calls[0] - now < 2200


def test_a_stop_flag_present_at_start_means_no_cycle_and_one_alert(env):
    conn, _, tmp = env
    for flag in ("BLOCKED.flag", "KILL_REPLY.flag", "KILL_LIVE.flag", "KILL_BACKFILL.flag"):
        (tmp / flag).write_text("x")
        calls = []
        mon, clock, alerts = make_monitor(tmp, conn, lambda guard: calls.append(1) or {})
        reason = mon.run(max_cycles=1)
        assert not calls and flag in reason and len(alerts) == 1, flag
        (tmp / flag).unlink()


def test_a_flag_that_appears_while_waiting_stops_everything_within_one_step(env):
    conn, _, tmp = env
    calls = []
    mon, clock, alerts = make_monitor(tmp, conn, lambda guard: calls.append(1) or {})
    original = clock.sleep
    clock.sleep = lambda s: (original(s), (tmp / "KILL_LIVE.flag").write_text("x") if len(clock.slept) == 2 else None)[0]
    mon.sleep = clock.sleep
    reason = mon.run(max_cycles=5)
    assert not calls and "KILL_LIVE.flag" in reason and len(alerts) == 1
    assert checkpoints.get(conn, "monitor_running") == "0"


def test_a_flag_that_appears_in_the_middle_of_a_cycle_stops_before_the_next_request(env):
    conn, _, tmp = env
    seen = []

    def cycle(guard):
        for step in range(5):
            guard()
            seen.append(step)
            if step == 1:
                (tmp / "KILL_BACKFILL.flag").write_text("x")
        return {}
    mon, _, alerts = make_monitor(tmp, conn, cycle)
    reason = mon.run(max_cycles=2)
    assert seen == [0, 1] and "KILL_BACKFILL.flag" in reason and len(alerts) == 1


def test_a_block_stops_everything_without_retry(env):
    conn, _, tmp = env
    calls = []

    def cycle(guard):
        calls.append(1)
        raise block_detector.BlockedError("captcha_or_human_check")
    mon, clock, alerts = make_monitor(tmp, conn, cycle)
    reason = mon.run(max_cycles=10)
    assert len(calls) == 1 and "block detected" in reason  # no automatic retry, ever
    assert not (tmp / scheduler.PID_NAME).exists()


def test_transient_failures_back_off_and_the_third_in_a_row_stops_with_an_alert(env):
    conn, _, tmp = env
    times = []

    def cycle(guard):
        times.append(clock.now)
        raise ConnectionError("network down")
    mon, clock, alerts = make_monitor(tmp, conn, cycle, rng=random.Random(9))
    reason = mon.run(max_cycles=10)
    assert len(times) == 3 and "3 failed cycles" in reason and len(alerts) == 1
    assert times[1] - times[0] >= 5 * 60 and times[2] - times[1] >= 10 * 60  # 5 then 10 minutes at least
    assert checkpoints.get(conn, "monitor_last_error") == "ConnectionError"


def test_a_success_resets_the_failure_count(env):
    conn, _, tmp = env
    outcomes = iter([ConnectionError("x"), ConnectionError("x"), None, ConnectionError("x"), ConnectionError("x"), None])

    def cycle(guard):
        item = next(outcomes)
        if item:
            raise item
        return {}
    mon, _, alerts = make_monitor(tmp, conn, cycle, rng=random.Random(2))
    mon.run(max_cycles=6)
    assert alerts == [] and checkpoints.get(conn, "monitor_failures") == "0"


def test_budget_exhaustion_waits_for_the_window_and_is_not_an_error(env):
    conn, _, tmp = env
    calls = []

    def cycle(guard):
        calls.append(clock.now)
        if len(calls) == 1:
            raise request_budget.BudgetExhausted("hour", 3000)
        return {}
    mon, clock, alerts = make_monitor(tmp, conn, cycle, rng=random.Random(6))
    mon.run(max_cycles=2)
    assert len(calls) == 2 and calls[1] - calls[0] >= 3000 and not alerts
    assert checkpoints.get(conn, "monitor_failures") in (None, "0")


def test_stop_request_ends_gracefully_without_an_alert(env):
    conn, _, tmp = env
    mon, clock, alerts = make_monitor(tmp, conn, lambda guard: {})
    mon.stop_requested = True
    assert "stop requested" in mon.run(max_cycles=3) and not alerts
    assert checkpoints.get(conn, "monitor_running") == "0" and not (tmp / scheduler.PID_NAME).exists()


def test_a_second_monitor_cannot_start_and_a_stale_pid_file_is_harmless(env):
    conn, _, tmp = env
    first, _, _ = make_monitor(tmp, conn, lambda guard: {})
    first.acquire()
    try:
        second, _, _ = make_monitor(tmp, conn, lambda guard: {})
        with pytest.raises(scheduler.AlreadyRunning):
            second.run(max_cycles=1)
        assert scheduler.lock_held(tmp)
    finally:
        first.release()
    assert not scheduler.lock_held(tmp)
    (tmp / scheduler.PID_NAME).write_text(json.dumps({"pid": 999999, "started_at": "2020-01-01 00:00:00"}))  # left by a crash
    third, _, _ = make_monitor(tmp, conn, lambda guard: {})
    assert "max cycles" in third.run(max_cycles=0)


def test_the_lock_is_released_by_the_kernel_when_the_process_dies(tmp_path):
    code = ("import sys, time; sys.path.insert(0, %r); from core import scheduler, db; "
            "m = scheduler.Monitor(%r, None, None); m.acquire(); print('locked', flush=True); time.sleep(60)" % (str(config.ROOT), str(tmp_path)))
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "locked" and scheduler.lock_held(tmp_path)
    proc.kill()  # kill -9: no cleanup code runs
    proc.wait()
    assert not scheduler.lock_held(tmp_path)  # nothing stale: the next start just works


# ---------------------------------------------------------------- the real tool against the mock (processes) ----------------
MOCK_CRED = {"SITE_USERNAME": "mockuser", "SITE_PASSWORD": "mock-credential-1"}


class Proc:
    def __init__(self, tmp, mock, extra=(), env_extra=None):
        self.tmp, self.mock = tmp, mock
        self.db, self.data = str(tmp / "mon.db"), str(tmp)
        self.alerts = tmp / "alerts.txt"
        self.cmd = [sys.executable, "tools/run_monitor.py", "--db", self.db, "--data-dir", self.data, "--session-path", str(tmp / "s.json"),
                    "--interval", "1", "--first-delay-max", "0", "--notify-file", str(self.alerts), "--no-analysis", *extra]
        self.env = dict(os.environ, ACCEPT_DELAY_SCALE="0", SESSION_STORAGE_PATH=str(tmp / "s.json"), **MOCK_CRED, **(env_extra or {}))
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen(self.cmd + ["--start"], cwd=config.ROOT, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return self.proc

    def run(self, *flags, timeout=60):
        return subprocess.run(self.cmd + list(flags), cwd=config.ROOT, env=self.env, capture_output=True, text=True, timeout=timeout)

    def query(self, sql):
        c = sqlite3.connect(self.db)
        try:
            row = c.execute(sql).fetchone()
            return row[0] if row else None
        except sqlite3.OperationalError:
            return None
        finally:
            c.close()

    def wait(self, sql, predicate, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            value = self.query(sql)
            if value is not None and predicate(value):
                return value
            if self.proc is not None and self.proc.poll() is not None and not predicate(self.query(sql) or 0):
                break
            time.sleep(0.2)
        raise AssertionError(f"timeout waiting for {sql!r}; process output: {self.output()}")

    def output(self):
        if self.proc is None or self.proc.poll() is None:
            return ""
        return self.proc.stdout.read() if self.proc.stdout else ""

    def cleanup(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()


def control(mock, **kw):
    requests.post(mock.base_url + "/__mock/control", json=kw, timeout=5)


def mock_log(mock):
    return requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]


CYCLES = "SELECT value FROM checkpoints WHERE key = 'monitor_cycles'"
RAW = "SELECT COUNT(*) FROM raw_leaks"


@pytest.fixture
def proc(tmp_path, mock):
    control(mock, reset_log=True, offset=0, total_pages=1)
    p = Proc(tmp_path, mock)
    yield p
    p.cleanup()
    control(mock, offset=0, mode="normal", total_pages=3)


def test_live_cycles_on_the_mock_store_new_threads_and_leave_old_ones_alone(proc, mock):
    proc.start()
    proc.wait(RAW, lambda n: n == 20)
    control(mock, offset=3)  # three new threads arrive on top
    proc.wait(RAW, lambda n: n == 23)
    proc.proc.send_signal(signal.SIGTERM)
    proc.proc.wait(timeout=30)
    gets = [e[1] for e in mock_log(mock) if e[0] == "GET" and e[1].startswith("/Thread-Synthetic-")]
    assert len(gets) == len(set(gets)) == 23  # every thread read exactly once: the archive is never re-crawled
    assert proc.query("SELECT COUNT(DISTINCT origin) FROM leaks") == 1 and proc.query("SELECT origin FROM leaks LIMIT 1") == "live"
    assert proc.query("SELECT COUNT(*) FROM raw_leaks WHERE scrape_run_id IS NULL") == 0                    # D-080: every live leak belongs to a recorded live run
    assert proc.query("SELECT COUNT(*) FROM scrape_runs WHERE mode = 'live' AND status = 'running'") == 0 and proc.query("SELECT COUNT(*) FROM scrape_runs WHERE mode = 'live'") >= 2
    assert not [e for e in mock_log(mock) if e[0] != "GET" and not e[1].startswith("/member.php")]  # read-only (login POST aside)


def test_kill_9_in_the_middle_then_restart_resumes_without_duplicates(proc, mock):
    proc.start()
    proc.wait(RAW, lambda n: n == 20)
    control(mock, offset=6)
    proc.proc.send_signal(signal.SIGKILL)  # hard kill, possibly in the middle of a cycle
    proc.proc.wait()
    assert not scheduler.lock_held(proc.data) and os.path.exists(os.path.join(proc.data, scheduler.PID_NAME))  # stale pid file, no lock
    stored_before = proc.query(RAW)
    assert stored_before >= 20
    proc.start()  # restart: the stale pid file does not matter
    proc.wait(RAW, lambda n: n == 26)
    time.sleep(2.5)
    assert proc.query(RAW) == 26 == proc.query("SELECT COUNT(DISTINCT source_post_id) FROM raw_leaks") == proc.query("SELECT COUNT(*) FROM leaks")
    gets = [e[1] for e in mock_log(mock) if e[1].startswith("/Thread-Synthetic-")]
    assert all(gets.count(g) <= 2 for g in set(gets)) and len(gets) <= 27  # at most the one thread that was in flight is read twice
    proc.proc.send_signal(signal.SIGTERM)
    proc.proc.wait(timeout=30)


def test_restart_after_a_long_gap_does_not_burst(proc, mock):
    c = sqlite3.connect(proc.db)
    from core import db as dbm
    dbm.init_db(proc.db)
    c.execute("INSERT OR REPLACE INTO checkpoints (key, value, updated_at) VALUES ('monitor_next_cycle_at', ?, 'x')", (f"{time.time() - 10 * 86400:.0f}",))
    c.commit()
    c.close()
    proc.cmd[proc.cmd.index("--interval") + 1] = "30"  # long interval: any extra cycle within the window would be a burst
    proc.start()
    proc.wait(CYCLES, lambda n: int(n) >= 1)
    time.sleep(4)
    assert int(proc.query(CYCLES)) == 1  # ten days "missed", exactly one cycle
    pages = [e for e in mock_log(mock) if e[1].startswith("/Forum-Databases")]
    assert [p[1] for p in pages] == ["/Forum-Databases?page=1", "/Forum-Databases?page=2"]  # one cycle on an empty database: page 1 + the (empty) page 2
    proc.proc.send_signal(signal.SIGTERM)
    proc.proc.wait(timeout=30)


def test_double_start_is_refused_and_stop_status_commands_work(proc, mock):
    proc.start()
    proc.wait(CYCLES, lambda n: int(n) >= 1)
    again = proc.run("--start")
    assert again.returncode == 2 and "REFUSED" in again.stdout
    status = proc.run("--status")
    assert "running: YES" in status.stdout and "reads used" in status.stdout
    stop = proc.run("--stop")
    assert stop.returncode == 0 and "stopped" in stop.stdout
    proc.proc.wait(timeout=30)
    assert proc.proc.returncode == 0 and not scheduler.lock_held(proc.data)
    assert "not running" in proc.run("--stop").stdout and "running: no" in proc.run("--status").stdout
    assert proc.query("SELECT value FROM checkpoints WHERE key = 'monitor_stop_reason'") == "stopped: stop requested"


def test_a_kill_flag_stops_the_running_monitor_at_once_with_an_alert_and_blocks_a_new_start(proc, mock, tmp_path):
    proc.start()
    proc.wait(CYCLES, lambda n: int(n) >= 1)
    (tmp_path / "KILL_LIVE.flag").write_text("owner")
    proc.proc.wait(timeout=30)
    assert proc.proc.returncode == 3
    assert "KILL_LIVE.flag" in proc.alerts.read_text() and len(proc.alerts.read_text().splitlines()) == 1
    log_len = len(mock_log(mock))
    time.sleep(1.5)
    assert len(mock_log(mock)) == log_len  # no request after the flag
    refused = proc.run("--start")
    assert refused.returncode == 2 and "KILL_LIVE.flag" in refused.stdout


def test_a_403_or_captcha_blocks_everything_no_retry(proc, mock, tmp_path):
    proc.start()
    proc.wait(CYCLES, lambda n: int(n) >= 1)
    control(mock, mode="403", reset_log=True)
    proc.proc.wait(timeout=40)
    assert proc.proc.returncode == 3 and (tmp_path / "BLOCKED.flag").exists()
    assert len(proc.alerts.read_text().splitlines()) == 1  # one alert, from the block detector
    assert len(mock_log(mock)) <= 2  # a single refused request (plus at most one redirect), then silence: no retry
    time.sleep(2)
    assert len(mock_log(mock)) <= 2
    assert proc.run("--start").returncode == 2  # BLOCKED.flag keeps it from starting until the owner deletes it


def test_background_start_and_stop(tmp_path, mock):
    control(mock, reset_log=True, offset=0)
    p = Proc(tmp_path, mock)
    try:
        started = p.run("--start", "--background")
        assert started.returncode == 0 and "started in the background" in started.stdout
        assert scheduler.lock_held(p.data) and (tmp_path / "logs" / "monitor.log").exists()
        p.wait(CYCLES, lambda n: int(n) >= 1)
        assert p.run("--stop").returncode == 0 and not scheduler.lock_held(p.data)
    finally:
        subprocess.run(["pkill", "-f", f"run_monitor.py --db {p.db}"], check=False)


def test_the_monitor_never_installs_or_starts_anything_by_itself():
    import pathlib
    text = (pathlib.Path(config.ROOT) / "tools" / "run_monitor.py").read_text() + (pathlib.Path(config.ROOT) / "core" / "scheduler.py").read_text()
    for forbidden in ("crontab", "systemctl", "@reboot", ".service", "/etc/", "launchd"):
        assert forbidden not in text, forbidden


# ---------------------------------------------------------------- audit follow-ups (D-045) ----------------------------------
def long_forum(top, per_page=10):
    pages = [list(range(i, max(i - per_page, 0), -1)) for i in range(top, 0, -per_page)]
    return FakeSite(pages)


def test_C1_a_long_downtime_gap_is_closed_over_several_cycles_without_a_hole(env):
    conn, site, _ = env
    old = FakeSite([[40, 39, 38]])
    conn.execute("INSERT INTO sites (id, name) SELECT 99, 'x' WHERE 0")
    for i in range(1, 41):  # the archive already holds 1..40
        dedup.store_thread(conn, site, ThreadData(f"t-{i}", str(i), f"http://x/{i}", f"t{i}", body_text=f"b{i}"), origin="backfill")
    forum = long_forum(100)  # 60 threads appeared while the monitor was off: 100..41 (six pages of ten)
    for _ in range(6):
        live_monitor.run_cycle(conn, site, forum.list_source, forum.thread_source)
    stored = {r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks")}
    assert stored == {f"t-{i}" for i in range(1, 101)}, sorted(set(f"t-{i}" for i in range(1, 101)) - stored)[:5]
    assert checkpoints.get(conn, live_monitor.FRONTIER_KEY) == "0"  # the gap is closed again
    forum.calls.clear()
    idle = live_monitor.run_cycle(conn, site, forum.list_source, forum.thread_source)
    assert idle.fetched_pages == 1 and not [c for c in forum.calls if c[0] == "thread"]  # and steady state is one page again


def test_K1_a_stop_request_inside_a_backfill_slice_is_never_counted_as_a_failed_thread(env):
    from core import backfill
    conn, site, _ = env
    fake = FakeSite([[3, 2, 1]])

    def stopping(row):
        raise MonitorStop("KILL_BACKFILL.flag exists")
    with pytest.raises(MonitorStop):
        backfill.run_backfill(conn, site, fake.list_source, stopping)
    assert checkpoints.get(conn, "backfill_failed_threads") is None and checkpoints.get(conn, "backfill_list_last_page") in (None, "0")
    assert conn.execute("SELECT status FROM scrape_runs").fetchone()[0] == "failed"


def test_K2_budget_exhaustion_is_not_a_login_failure_nor_a_failed_cycle(env, monkeypatch):
    from adapters.darkforums import auth
    from core import fetch
    conn, site, tmp = env
    monkeypatch.setenv("SITE_USERNAME", MOCK_CRED["SITE_USERNAME"])  # hermetic: must not depend on the owner's .env
    monkeypatch.setenv("SITE_PASSWORD", MOCK_CRED["SITE_PASSWORD"])

    def spent(*a, **k):
        raise request_budget.BudgetExhausted("hour", 120)
    monkeypatch.setattr(fetch, "fetch_page", spent)
    alerts = []
    with pytest.raises(request_budget.BudgetExhausted):
        auth.login(str(tmp / "s.json"), data_dir=tmp, notify=alerts.append, sleep=lambda s: None)
    assert alerts == []  # no false "auto login failed 3 times" alert


def test_K3_future_dated_budget_rows_cannot_lock_the_budget(tmp_path):
    import sqlite3 as sq
    request_budget.charge(tmp_path)
    c = sq.connect(request_budget.path_for(tmp_path))
    c.executemany("INSERT INTO request_log (ts, kind) VALUES (?, 'read')", [(time.time() + 3 * 365 * 86400,)] * 130)
    c.commit()
    c.close()
    request_budget.charge(tmp_path)  # does not raise: the rows from a wrong clock are discarded
    assert request_budget.usage(tmp_path)[0] == 2


def test_K3_a_clock_set_back_while_waiting_pulls_the_due_time_in(env):
    conn, _, tmp = env
    calls = []
    clock = Clock()
    mon, _, _ = make_monitor(tmp, conn, lambda guard: calls.append(clock.now) or {}, clock=clock)
    mon.sleep = lambda s: clock.sleep(s)
    checkpoints.set(conn, "monitor_next_cycle_at", f"{clock.now + 600:.0f}")
    original = clock.sleep

    def jump_back(seconds):
        original(seconds)
        if len(clock.slept) == 3:
            clock.now -= 5 * 365 * 86400  # NTP / WSL drift: the wall clock is suddenly years in the past
    mon.sleep = jump_back
    started = clock.now
    mon.run(max_cycles=1)
    assert calls and calls[0] < started + 5 * 365 * 86400 - 4 * 365 * 86400 and len(clock.slept) < 5000  # the cycle still ran soon after


@pytest.mark.parametrize("garbage", ["abc", "nan", "inf", "-5", "", "1e999", "[1]"])
def test_K4_garbage_checkpoint_values_never_stop_the_monitor_or_break_the_dashboard(env, garbage):
    conn, _, tmp = env
    for key in ("monitor_next_cycle_at", "monitor_heartbeat", "monitor_failures"):
        checkpoints.set(conn, key, garbage)
    calls = []
    mon, _, _ = make_monitor(tmp, conn, lambda guard: calls.append(1) or {})
    mon.run(max_cycles=1)
    assert calls == [1]
    state = scheduler.read_state(conn, tmp)
    assert state["next_cycle_at"] is None or isinstance(state["next_cycle_at"], str)


def test_K5_deleting_monitor_lock_ends_the_monitor_and_cannot_create_a_second_one(env):
    conn, _, tmp = env
    seen = []

    def cycle(guard):
        seen.append(1)
        (tmp / scheduler.LOCK_NAME).unlink()  # somebody removes the lock file while we hold it
        guard()
        seen.append("not reached")
        return {}
    mon, _, alerts = make_monitor(tmp, conn, cycle)
    reason = mon.run(max_cycles=3)
    assert seen == [1] and "monitor.lock was removed" in reason and len(alerts) == 1


def test_K7_a_flag_that_appears_while_a_request_waits_for_its_turn_stops_that_request(tmp_path, mock):
    from core import fetch
    rate_limiter.configure(tmp_path, scale=0.0)
    original = rate_limiter.wait_turn

    def wait_then_flag(kind, **kw):
        original(kind, **kw)
        (tmp_path / "KILL_LIVE.flag").write_text("owner")  # appears during the limiter's sleep
    try:
        import unittest.mock as um
        with um.patch.object(rate_limiter, "wait_turn", wait_then_flag):
            with pytest.raises(block_detector.KillFlagError):
                fetch.fetch_page(mock.base_url + "/member.php?action=login", data_dir=tmp_path)
        requests.post(mock.base_url + "/__mock/control", json={"reset_log": True})
        with pytest.raises(block_detector.KillFlagError):  # and before: a flag that is already there stops it at the door
            fetch.fetch_page(mock.base_url + "/member.php?action=login", data_dir=tmp_path)
        assert requests.get(mock.base_url + "/__mock/state").json()["log"] == []
    finally:
        rate_limiter.configure(None)


def test_K7_a_kill_flag_of_any_kind_even_a_directory_stops_requests(tmp_path):
    (tmp_path / "KILL_WHATEVER.flag").mkdir()
    assert block_detector.kill_flag(tmp_path) == "KILL_WHATEVER.flag"
    with pytest.raises(block_detector.KillFlagError):
        block_detector.guard_all_flags(tmp_path)


def test_K8_background_start_is_refused_when_one_is_running(tmp_path, mock):
    holder = scheduler.Monitor(tmp_path, None, None)
    holder.acquire()
    try:
        p = Proc(tmp_path, mock)
        out = p.run("--start", "--background")
        assert out.returncode == 2 and "already running" in out.stdout
    finally:
        holder.release()
