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
    assert threads_fetched(fake) == ["t-21", "t-22"] and summary["live_new"] == 2 and summary["session_leaks_stored"] == 2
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
    code = rehearse(tmp_path, "--watch", "--leaks", "2", "--minutes", "3")
    out = capsys.readouterr().out
    t.join(timeout=5)
    log = requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]
    fetched = [p for m, p in log if m == "GET" and p.startswith("/Thread-Synthetic-")]
    assert code == 0 and "WATCH session" in out and "session complete: 2 leaks stored" in out and "تسريبات انقرأت: 2/2" in out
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
