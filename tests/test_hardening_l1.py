"""Hardening review, lens 1 (logic/flow): regression tests for L1-01, L1-02, L1-03."""
import pytest

from adapters.darkforums import reply
from adapters.darkforums.list_scraper import ListPage, ThreadRow
from adapters.darkforums.thread_scraper import ThreadData
from core import config, db, dedup, live_monitor, monitor_cycle, rate_limiter
from core.live_monitor import MonitorStop
from tests.test_reply import FakeSender, MOCK, queued_leak


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield conn, dedup.ensure_site(conn), tmp_path
    conn.close()
    rate_limiter.configure(None)


class Site:
    """Fake sources. page_tid maps a row tid to the id the thread PAGE reports ('' = a page without reply form / ?tid=)."""

    def __init__(self, ids, page_tid=None):
        self.ids, self.page_tid, self.calls = ids, page_tid or {}, []

    def list_source(self, n):
        ids = self.ids if n == 1 else []
        return ListPage(threads=[ThreadRow(f"t-{i}", str(i), f"http://127.0.0.1:1/Thread-{i}", f"title {i}", views=1, replies=0) for i in ids],
                        current_page=n, total_pages=1)

    def thread_source(self, row):
        self.calls.append(row.source_post_id)
        tid = self.page_tid.get(row.tid, row.tid)
        return ThreadData(f"t-{tid}", tid, row.url, row.title, body_text="body " + row.title)


def test_L1_01_threads_whose_page_has_no_tid_do_not_collide(env):
    conn, site, _ = env
    s = Site([2, 1], page_tid={"1": "", "2": ""})
    r = live_monitor.run_cycle(conn, site, s.list_source, s.thread_source)
    assert r.stored == 2 and r.duplicates == 0
    assert sorted(x[0] for x in conn.execute("SELECT source_post_id FROM raw_leaks")) == ["t-1", "t-2"]


def test_L1_01_a_page_id_that_differs_from_the_row_id_is_not_refetched_for_ever(env):
    conn, site, _ = env
    s = Site([2, 1], page_tid={"1": "999", "2": "998"})
    live_monitor.run_cycle(conn, site, s.list_source, s.thread_source)
    s.calls.clear()
    live_monitor.run_cycle(conn, site, s.list_source, s.thread_source)
    assert s.calls == []  # known by the row id: only the list page is read


class StopAfter:
    def __init__(self, n):
        self.n = n

    def __call__(self):
        self.n -= 1
        if self.n < 0:
            raise MonitorStop("stop requested")


def test_L1_02_the_pilot_leak_cap_survives_a_cycle_that_is_cut_after_storing(env):
    conn, site, tmp = env
    s = Site(list(range(10, 0, -1)))
    cycle = monitor_cycle.make_cycle(conn, site, s.list_source, s.thread_source, data_dir=tmp, pilot=True)
    with pytest.raises(MonitorStop):
        cycle(StopAfter(6))  # list + 2 threads, then the stop request
    stored = conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0]
    assert 1 <= stored < config.PILOT_MAX_LEAKS
    with pytest.raises(live_monitor.MonitorDone):
        cycle(lambda: None)  # the restart finishes the pilot
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == config.PILOT_MAX_LEAKS


def test_L1_02_reset_pilot_moves_the_baseline_not_the_data(env):
    from core import checkpoints
    conn, site, tmp = env
    s = Site(list(range(10, 0, -1)))
    cycle = monitor_cycle.make_cycle(conn, site, s.list_source, s.thread_source, data_dir=tmp, pilot=True)
    with pytest.raises(live_monitor.MonitorDone):
        cycle(lambda: None)
    checkpoints.set(conn, "pilot_baseline", conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0])  # what --reset-pilot does
    with pytest.raises(live_monitor.MonitorDone):
        cycle(lambda: None)
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 2 * config.PILOT_MAX_LEAKS


@pytest.fixture
def rconn(tmp_path):
    path = tmp_path / "r.db"
    db.init_db(path)
    c = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield c
    c.close()
    rate_limiter.configure(None)


def test_L1_03_a_reply_that_went_out_without_a_stored_reveal_is_not_left_queued_and_silent(rconn):
    lid = queued_leak(rconn)
    leak = rconn.execute("SELECT * FROM leaks WHERE id = ?", (lid,)).fetchone()
    rconn.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) "
                  "VALUES (?, ?, ?, 'reply', 'Thanks for sharing.', datetime('now'), 'success')", (leak["site_id"], lid, leak["external_id"]))
    rconn.commit()
    sender = FakeSender()
    r = reply.send_reply(rconn, lid, sender=sender, sel=MOCK)
    assert not r.sent and not sender.texts  # never a second POST
    row = rconn.execute("SELECT hidden_content_status, needs_manual_attention, reply_note FROM leaks WHERE id = ?", (lid,)).fetchone()
    assert row[0] == "failed" and row[1] == 1 and "check the thread by hand" in row[2]
