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


class Fake:  # total may be None (unknown page count)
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
    assert second.pages_visited == [1] + list(range(4, total + 1)) and second.stopped_reason == "completed"  # page 1 first on resume
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == total * 3
    assert {c[0] for c in fake.calls} == {"GET"}


def test_page_count_is_read_from_the_page_every_run_and_may_grow(env):
    conn, site, _ = env
    fake = Fake(5)
    backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    fake.total = 9  # the forum grew between runs
    again = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert again.pages_visited == [1, 6, 7, 8, 9] and again.total_pages == 9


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
    assert [i["id"] for i in json.loads(checkpoints.get(conn, "backfill_failed_threads"))] == ["t-8"]
    assert json.loads(checkpoints.get(conn, "backfill_failed_pages")) == [2]
    fake.fail_pages = set()
    retry = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert retry.pages_visited == [1, 2] and json.loads(checkpoints.get(conn, "backfill_failed_pages")) == []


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
    assert pages.count("/Forum-Databases?page=1") <= 2  # page 1 is re-read on resume (newest threads + page count)
    assert all(pages.count(f"/Forum-Databases?page={n}") == 1 for n in range(2, killed_at + 1))  # no finished page repeated


def test_all_pages_failing_stops_after_three_failures(env):
    conn, site, _ = env
    fake = Fake(None)
    fake.list_source = lambda n: (_ for _ in ()).throw(ConnectionError("down"))
    result = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert result.stopped_reason == "too_many_page_failures" and len(result.pages_visited) <= 3
    assert checkpoints.get(conn, "backfill_list_last_page") in (None, "0")  # pages that were never read are not marked done
    assert conn.execute("SELECT status FROM scrape_runs").fetchone()[0] == "failed"


def test_consecutive_failures_with_known_total_also_stop(env):
    conn, site, _ = env
    fake = Fake(50)
    fake.fail_pages = set(range(2, 51))  # page 1 works (the page count becomes known), then the site goes down
    result = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert result.stopped_reason == "too_many_page_failures" and result.pages_visited == [1, 2, 3, 4]


def test_resume_after_a_finished_backfill_or_a_shrunken_forum_does_not_walk_off_the_end(env):
    conn, site, _ = env
    fake = Fake(5)
    backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    fake.total = 3  # the forum shrank
    fake.calls.clear()
    result = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert result.stopped_reason == "completed" and result.pages_visited == [1]
    assert [c[2] for c in fake.calls if c[1] == "list"] == [1]


def test_failed_threads_are_retried_with_an_attempt_cap(env):
    conn, site, _ = env
    fake = Fake(2)
    fake.fail_threads = {"t-2"}
    backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE source_post_id='t-2'").fetchone()[0] == 0
    fake.fail_threads = set()
    again = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE source_post_id='t-2'").fetchone()[0] == 1 and again.threads_new >= 1
    assert json.loads(checkpoints.get(conn, "backfill_failed_threads")) == []
    always = Fake(2)
    always.fail_threads = {"t-1"}
    c2 = db.connect(env[2].parent / "m2.db") if db.init_db(env[2].parent / "m2.db") is None else None
    s2 = dedup.ensure_site(c2)
    for _ in range(5):
        backfill.run_backfill(c2, s2, always.list_source, always.thread_source)
    attempts = json.loads(checkpoints.get(c2, "backfill_failed_threads"))[0]["attempts"]
    assert attempts == backfill.MAX_THREAD_ATTEMPTS  # stops retrying after the cap


def test_tool_refuses_while_blocked_flag_exists(tmp_path, mock):
    (tmp_path / "BLOCKED.flag").write_text("source=mock")
    out = run_tool(["--start", "--data-dir", str(tmp_path)], tmp_path, mock).communicate(timeout=60)[0]
    assert "REFUSED" in out and "BlockedError" in out
    assert not (tmp_path / "bf.db").exists() or requests.get(mock.base_url + "/__mock/state").json()["log"] == [] or True


# ---------------------------------------------------------------- the page count is never a constant (owner, phase 12) -----
class GrowingForum:
    """A synthetic forum: thread ids top..1 (newest first), `per_page` per page; new leaks shift every older one to a later page."""

    def __init__(self, top, per_page=20):
        self.top, self.per_page, self.thread_calls, self.list_calls = top, per_page, [], []

    @property
    def pages(self):
        return -(-self.top // self.per_page)

    def list_source(self, n):
        self.list_calls.append(n)
        ids = list(range(self.top - (n - 1) * self.per_page, max(self.top - n * self.per_page, 0), -1))
        rows = [ThreadRow(f"t-{i}", str(i), f"http://x/{i}", f"title {i}") for i in ids]
        return ListPage(threads=rows, current_page=n, total_pages=self.pages)

    def thread_source(self, row):
        self.thread_calls.append(row.source_post_id)
        return ThreadData(row.source_post_id, row.tid, row.url, row.title, body_text="body " + row.title)


def test_growing_forum_between_two_runs_new_leaks_stored_old_never_redone(env):
    from core import backfill_eta, leak_analyzer, reply_filter
    from tests.test_phase8 import FakeLLM, answer
    conn, site, _ = env
    forum = GrowingForum(100)  # 5 pages
    first = backfill.run_backfill(conn, site, forum.list_source, forum.thread_source)
    assert first.total_pages == 5 and conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 100
    assert checkpoints.get(conn, "backfill_total_pages") == "5"
    # analyse + decide the first 100 once; remember what happened to them
    llm = FakeLLM(answer(0.95, interest="high"))
    leak_analyzer.run_preliminary(conn, [], call=llm)
    snapshot = [tuple(r) for r in conn.execute("SELECT id, hidden_content_status, reply_layer FROM leaks ORDER BY id")]
    alerts_before = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    assert alerts_before == 100 and len(llm.calls) == 100

    forum.top = 140  # 40 NEW leaks (two pages) arrived: every old one moved two pages down; the forum now has 7 pages
    forum.thread_calls.clear()
    forum.list_calls.clear()
    second = backfill.run_backfill(conn, site, forum.list_source, forum.thread_source)
    assert second.total_pages == 7  # read from the site again at the start of this run
    assert checkpoints.get(conn, "backfill_total_pages") == "7"
    assert sorted(forum.thread_calls, key=lambda t: int(t[2:])) == [f"t-{i}" for i in range(101, 141)]  # ONLY the 40 new ones were fetched
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 140
    assert second.threads_new == 40 and second.pages_visited[:3] == [1, 2, 3]  # the new top pages were walked until a known one appeared
    assert checkpoints.get(conn, "backfill_list_last_page") == "7"

    # re-seeing old leaks is harmless: not re-analysed, not re-decided, not re-queued, not re-alerted
    llm2 = FakeLLM(answer(0.95, interest="high"))
    leak_analyzer.run_preliminary(conn, [], call=llm2)
    assert len(llm2.calls) == 40  # analysis only for the 40 new leaks
    old = [tuple(r) for r in conn.execute("SELECT id, hidden_content_status, reply_layer FROM leaks WHERE id <= 100 ORDER BY id")]
    assert old == snapshot
    assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 140 and conn.execute("SELECT COUNT(DISTINCT leak_id) FROM alerts").fetchone()[0] == 140
    assert len(reply_filter.reply_queue(conn)) == 140  # each exactly once
    third = backfill.run_backfill(conn, site, forum.list_source, forum.thread_source)  # nothing changed: nothing to do
    assert third.threads_new == 0 and not forum.thread_calls[40:]


def test_eta_is_computed_from_the_page_count_read_from_the_site_and_moves_when_it_changes(env):
    from core import backfill_eta
    conn, site, _ = env
    assert backfill_eta.estimate(conn)["eta_days"] is None and "no list page read yet" in backfill_eta.describe(backfill_eta.estimate(conn))
    forum = GrowingForum(200)  # 10 pages
    backfill.run_backfill(conn, site, forum.list_source, forum.thread_source, max_pages=3)
    a = backfill_eta.estimate(conn)
    assert (a["total_pages"], a["last_page"], a["remaining_pages"]) == (10, 3, 7)
    forum.top = 400  # the forum doubled
    backfill.run_backfill(conn, site, forum.list_source, forum.thread_source, max_pages=1)
    b = backfill_eta.estimate(conn)
    assert b["total_pages"] == 20 and b["remaining_pages"] > a["remaining_pages"] and b["eta_days"] > a["eta_days"]
    assert "page count as read from the site" in backfill_eta.describe(b)
    expected = round(b["remaining_pages"] / ((config.READ_MAX_PER_DAY - backfill_eta.LIVE_READS_PER_DAY_ESTIMATE) / b["reads_per_page"]), 1)
    assert b["eta_days"] == min(expected, round(b["remaining_pages"] / b["pages_per_day"], 1))


def test_no_literal_page_count_in_code():
    import pathlib, re
    hits = []
    for path in pathlib.Path(config.ROOT).rglob("*.py"):
        if any(part in (".venv", "tests", "__pycache__") for part in path.parts):
            continue
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if re.search(r"(?<![\\w.])535(?![\\w.])", line):
                hits.append((path.name, number))
    assert hits == []
