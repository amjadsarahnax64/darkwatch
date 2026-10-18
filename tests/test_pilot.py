"""Pilot mode of the monitor (P12-B): hard caps on leaks and reads, newest page only. Mock server / fake sources only."""
import os
import subprocess
import sys

import pytest
import requests

from adapters.darkforums.list_scraper import ListPage, ThreadRow
from adapters.darkforums.thread_scraper import ThreadData
from core import config, db, dedup, live_monitor, rate_limiter, request_budget
from core.monitor_cycle import make_cycle


class Site:
    def __init__(self, n):
        self.ids, self.calls = list(range(n, 0, -1)), []  # newest first

    def list_source(self, page):
        self.calls.append(("list", page))
        ids = self.ids if page == 1 else [i - 100 * page for i in self.ids]
        return ListPage(threads=[ThreadRow(f"t-{i}", str(i), f"http://x/{i}", f"title {i}") for i in ids], current_page=page, total_pages=500)

    def thread_source(self, row):
        self.calls.append(("thread", row.source_post_id))
        return ThreadData(row.source_post_id, row.tid, row.url, row.title, body_text="body " + row.title)


@pytest.fixture
def env(tmp_path):
    db.init_db(tmp_path / "p.db")
    conn = db.connect(tmp_path / "p.db")
    rate_limiter.configure(tmp_path, scale=0.0)
    yield conn, dedup.ensure_site(conn), tmp_path
    conn.close()
    rate_limiter.configure(None)


def test_first_pilot_cycle_on_an_empty_db_reads_one_page_and_at_most_three_threads(env):
    conn, site, tmp = env
    fake = Site(40)
    cycle = make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, pilot=True)
    with pytest.raises(live_monitor.MonitorDone):
        cycle(lambda: None)
    assert fake.calls.count(("list", 1)) == 1 and not [c for c in fake.calls if c[0] == "list" and c[1] != 1]  # never walks back
    assert [c[1] for c in fake.calls if c[0] == "thread"] == ["t-38", "t-39", "t-40"]  # the 3 NEWEST ones
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == config.PILOT_MAX_LEAKS
    assert len(fake.calls) <= 4 < config.PILOT_MAX_REQUESTS


def test_a_finished_pilot_does_nothing_more(env):
    conn, site, tmp = env
    fake = Site(10)
    cycle = make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, pilot=True)
    with pytest.raises(live_monitor.MonitorDone):
        cycle(lambda: None)
    fake.calls.clear()
    with pytest.raises(live_monitor.MonitorDone):
        cycle(lambda: None)
    assert fake.calls == []


def test_the_lifetime_read_cap_is_hard_and_survives_restarts(tmp_path):
    rate_limiter.configure(tmp_path, scale=0.0, pilot_cap=config.PILOT_MAX_REQUESTS)
    try:
        for _ in range(config.PILOT_MAX_REQUESTS):
            rate_limiter.wait_turn("read")
        with pytest.raises(request_budget.PilotCapReached):
            rate_limiter.wait_turn("read")
        assert request_budget.total_used(tmp_path, "pilot") == config.PILOT_MAX_REQUESTS
        rate_limiter.configure(tmp_path, scale=0.0, pilot_cap=config.PILOT_MAX_REQUESTS)  # a "restart"
        with pytest.raises(request_budget.PilotCapReached):
            rate_limiter.wait_turn("read")
        request_budget.reset_total(tmp_path, "pilot")
        rate_limiter.wait_turn("read")
    finally:
        rate_limiter.configure(None)


def test_pilot_cap_is_not_a_wait_the_scheduler_ends_cleanly():
    assert issubclass(request_budget.PilotCapReached, request_budget.BudgetExhausted)
    assert config.PILOT_MAX_LEAKS == 3 and config.PILOT_MAX_REQUESTS <= 25


def test_pilot_on_the_mock_stops_by_itself_refuses_a_restart_and_reset_reopens_it(tmp_path, mock):
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "offset": 0, "total_pages": 50}, timeout=5)
    base = [sys.executable, "tools/run_monitor.py", "--db", str(tmp_path / "pm.db"), "--data-dir", str(tmp_path), "--session-path", str(tmp_path / "s.json"),
            "--interval", "1", "--first-delay-max", "0", "--notify-file", str(tmp_path / "alerts.txt"), "--no-analysis", "--pilot", "--with-backfill"]
    from tests.test_monitor import MOCK_CRED
    env_ = dict(os.environ, ACCEPT_DELAY_SCALE="0", SESSION_STORAGE_PATH=str(tmp_path / "s.json"), **MOCK_CRED)
    run = lambda *a: subprocess.run(base + list(a), cwd=config.ROOT, env=env_, capture_output=True, text=True, timeout=90)
    try:
        first = run("--start")
        assert "monitor ended: finished: pilot complete" in first.stdout, first.stdout + first.stderr
        import sqlite3
        c = sqlite3.connect(tmp_path / "pm.db")
        assert c.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == 3
        c.close()
        log = requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]
        gets = [e for e in log if e[0] == "GET"]
        assert len(gets) <= config.PILOT_MAX_REQUESTS and not [e for e in gets if "page=2" in e[1]]
        assert not (tmp_path / "alerts.txt").exists() or "pilot" not in (tmp_path / "alerts.txt").read_text().lower()  # a clean end is not an alert
        again = run("--start")
        assert again.returncode == 2 and "pilot is finished" in again.stdout
        assert "pilot: 3/3 leaks" in run("--status").stdout
        assert run("--reset-pilot").returncode == 0
        assert "pilot is finished" not in run("--status").stdout
    finally:
        requests.post(mock.base_url + "/__mock/control", json={"offset": 0, "mode": "normal", "total_pages": 3}, timeout=5)
