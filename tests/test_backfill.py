import json
import os
import signal
import subprocess
import sys
import time

import pytest
import requests

from adapters.darkforums.list_scraper import ListPage, ThreadRow
from adapters.darkforums.thread_scraper import ThreadData
from core import backfill, block_detector, checkpoints, config, db, dedup
from core.site_guard import RealSiteRefused


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    yield conn, dedup.ensure_site(conn), path
    conn.close()


class Fake:
    """Fake site: `total` pages x 3 threads; records every call (always GET)."""

    def __init__(self, total, per_page=3):
        self.total, self.per_page, self.calls, self.fail_threads, self.fail_pages = total, per_page, [], set(), set()

    def list_source(self, n):
        self.calls.append(("GET", "list", n))
        if n in self.fail_pages:
            raise ConnectionError("page down")
        rows = [ThreadRow(f"t-{(n - 1) * self.per_page + i}", str((n - 1) * self.per_page + i), f"http://x/{n}-{i}", f"title {n}-{i}")
                for i in range(1, self.per_page + 1)]
        return ListPage(threads=rows, current_page=n, total_pages=self.total)

    def thread_source(self, row):
        self.calls.append(("GET", "thread", row.source_post_id))
        if row.source_post_id in self.fail_threads:
            raise ValueError("bad thread")
        return ThreadData(row.source_post_id, row.tid, row.url, row.title, body_text=f"body {row.title}")


@pytest.mark.parametrize("total", [7, 12])
def test_resume_from_checkpoint_dynamic_page_count(env, total):
    conn, site, _ = env
    fake = Fake(total)
    first = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source, max_pages=3)
    assert first.pages_visited == [1, 2, 3] and first.stopped_reason == "max_pages"
    assert checkpoints.get(conn, "backfill_list_last_page") == "3"
    second = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert second.pages_visited == list(range(4, total + 1)) and second.stopped_reason == "completed"
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == total * 3
    assert {c[0] for c in fake.calls} == {"GET"}


def test_page_count_is_read_from_the_page_every_run_and_may_grow(env):
    conn, site, _ = env
    fake = Fake(5)
    backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    fake.total = 9  # the forum grew between runs
    again = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert again.pages_visited == [6, 7, 8, 9] and again.total_pages == 9


def test_unknown_page_count_never_guessed(env):
    conn, site, _ = env
    fake = Fake(5)
    original = fake.list_source
    fake.list_source = lambda n: (lambda p: (setattr(p, "total_pages", None), p)[1])(original(n))
    result = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert result.stopped_reason == "page_count_unknown" and result.pages_visited == [1]


def test_bad_thread_and_bad_page_never_stop_the_batch_and_are_retried(env):
    conn, site, _ = env
    fake = Fake(4)
    fake.fail_threads, fake.fail_pages = {"t-8"}, {2}
    result = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert result.pages_visited == [1, 2, 3, 4] and result.page_errors == [(2, "ConnectionError")]
    assert result.thread_errors == [(3, "t-8", "ValueError")]
    assert json.loads(checkpoints.get(conn, "backfill_failed_pages")) == [2]
    fake.fail_pages = set()
    retry = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert retry.pages_visited == [2] and json.loads(checkpoints.get(conn, "backfill_failed_pages")) == []


def test_stored_threads_are_not_fetched_again(env):
    conn, site, _ = env
    fake = Fake(2)
    backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    checkpoints.set(conn, "backfill_list_last_page", 0)  # force a second pass over the same pages
    fake.calls.clear()
    result = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert result.threads_new == 0 and result.threads_duplicate == 6 and not [c for c in fake.calls if c[1] == "thread"]
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == 6


def test_block_stops_everything_and_marks_the_run(env):
    conn, site, _ = env
    fake = Fake(5)

    def blocked(row):
        raise block_detector.BlockedError("captcha")
    with pytest.raises(block_detector.BlockedError):
        backfill.run_backfill(conn, site, fake.list_source, blocked)
    assert conn.execute("SELECT status FROM scrape_runs").fetchone()[0] == "halted_block"
    assert checkpoints.get(conn, "backfill_list_last_page") in (None, "0")  # the unfinished page is not marked done
    with pytest.raises(RealSiteRefused):
        backfill.run_backfill(conn, site, fake.list_source, lambda r: (_ for _ in ()).throw(RealSiteRefused("x")))


def test_kill_switch_and_stop_request(env, monkeypatch):
    conn, site, _ = env
    fake = Fake(5)
    monkeypatch.setattr(config, "ENABLE_BACKFILL", False)
    off = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert off.stopped_reason == "kill_switch" and not fake.calls
    monkeypatch.setattr(config, "ENABLE_BACKFILL", True)
    stop = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source, should_stop=lambda: True)
    assert stop.stopped_reason == "stop_requested" and not fake.calls


def test_empty_list_page_is_a_page_error_not_silent_success(env):
    conn, site, _ = env
    fake = Fake(2)
    fake.per_page = 0
    result = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert result.page_errors and json.loads(checkpoints.get(conn, "backfill_failed_pages"))


# ---- the real tool against the mock: kill the process mid-run, restart, it resumes -------------------------
def run_tool(args, tmp_path, mock, timeout=120):
    env = dict(os.environ, ACCEPT_DELAY_SCALE="0", SITE_USERNAME="mockuser", SITE_PASSWORD="mock-credential-1",
               SESSION_STORAGE_PATH=str(tmp_path / "s.json"))
    return subprocess.Popen([sys.executable, "tools/run_backfill.py", "--db", str(tmp_path / "bf.db"), "--list-path", "/Forum-Databases"] + args,
                            cwd=config.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def test_tool_requires_manual_start(tmp_path, mock):
    out = run_tool([], tmp_path, mock).communicate(timeout=60)[0]
    assert "not started" in out


def test_tool_kill_and_resume_on_mock(tmp_path, mock):
    requests.post(mock.base_url + "/__mock/control", json={"total_pages": 4, "reset_log": True})
    proc = run_tool(["--start"], tmp_path, mock)
    deadline = time.time() + 90
    conn = None
    while time.time() < deadline:
        time.sleep(0.3)
        if (tmp_path / "bf.db").exists():
            conn = conn or db.connect(tmp_path / "bf.db")
            if checkpoints.get(conn, "backfill_list_last_page") not in (None, "0"):
                break
    proc.send_signal(signal.SIGKILL)  # hard kill in the middle of the run
    proc.wait()
    killed_at = int(checkpoints.get(conn, "backfill_list_last_page") or 0)
    assert 1 <= killed_at <= 4
    out = run_tool(["--start"], tmp_path, mock).communicate(timeout=120)[0]
    assert "stopped=completed" in out, out
    assert int(checkpoints.get(conn, "backfill_list_last_page")) == 4
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 80  # 4 pages x 20 threads, none twice
    log = requests.get(mock.base_url + "/__mock/state").json()["log"]
    assert not [e for e in log if e[0] != "GET" and e[1].startswith(("/Forum", "/Thread"))]
    pages = [e[1] for e in log if e[1].startswith("/Forum-Databases")]
    assert pages.count("/Forum-Databases?page=1") == 1  # the restart did not begin from zero
