"""Hardening review, lens 5 (scale + chaos): regression tests for L5-01 .. L5-04."""
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from adapters.darkforums import reply
from adapters.darkforums.list_scraper import ListPage
from core import block_detector, db, dedup, discord_notify, fetch, live_monitor, rate_limiter
from dashboard.server import RunningDashboard
from tests.test_reply import FakeSender, MOCK, queued_leak
from tools import run_backfill


class Hostile(BaseHTTPRequestHandler):
    status, hits = 403, []

    def do_GET(self):
        Hostile.hits.append(self.path)
        self.send_response(Hostile.status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body>denied</body></html>")

    log_message = lambda *a: None  # noqa: E731


@pytest.fixture
def hostile(tmp_path, monkeypatch):
    alerts = []
    monkeypatch.setattr(discord_notify, "send_alert", lambda text, *a, **k: alerts.append(text) or True)
    rate_limiter.configure(tmp_path, scale=0.0)
    Hostile.hits = []
    srv = HTTPServer(("127.0.0.1", 0), Hostile)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, alerts, tmp_path
    srv.shutdown()
    rate_limiter.configure(None)


@pytest.mark.parametrize("status", [403, 429])
def test_L5_01_a_403_or_429_in_backfill_sources_blocks_at_once_and_stays_blocked(hostile, status):
    srv, alerts, tmp = hostile
    Hostile.status = status
    list_source, thread_source = run_backfill.make_sources(None, f"http://127.0.0.1:{srv.server_port}", "/Forum", data_dir=tmp)
    with pytest.raises(block_detector.BlockedError):
        list_source(1)
    assert (tmp / "BLOCKED.flag").exists() and len(alerts) == 1 and len(Hostile.hits) == 1
    with pytest.raises(block_detector.BlockedError):
        list_source(2)  # no further request after the block
    assert len(Hostile.hits) == 1


@pytest.mark.parametrize("status", [403, 429])
def test_L5_01_a_403_or_429_on_the_reply_tools_page_read_blocks(hostile, status):
    srv, alerts, tmp = hostile
    Hostile.status = status
    sender = reply.HttpReplySender(None, sel=MOCK, data_dir=tmp)
    with pytest.raises(block_detector.BlockedError):
        sender.fetch(f"http://127.0.0.1:{srv.server_port}/Thread-1")
    assert (tmp / "BLOCKED.flag").exists() and len(alerts) == 1


def test_L5_02_an_http_error_page_is_a_failure_not_an_empty_page(hostile):
    srv, _, tmp = hostile
    Hostile.status = 500
    list_source, _ = run_backfill.make_sources(None, f"http://127.0.0.1:{srv.server_port}", "/Forum", data_dir=tmp)
    with pytest.raises(fetch.HttpStatusError):
        list_source(1)
    assert not (tmp / "BLOCKED.flag").exists()


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    yield conn, dedup.ensure_site(conn)
    conn.close()


def test_L5_02_a_live_list_page_without_rows_fails_the_cycle(env):
    conn, site = env
    with pytest.raises(ValueError):
        live_monitor.run_cycle(conn, site, lambda n: ListPage(threads=[], current_page=n), lambda row: None)


def test_L5_02_a_cycle_where_every_thread_fetch_fails_is_a_failure(env):
    from adapters.darkforums.list_scraper import ThreadRow
    conn, site = env
    rows = [ThreadRow(f"t-{i}", str(i), f"http://127.0.0.1:1/Thread-{i}", f"t{i}") for i in (3, 2, 1)]

    def broken(row):
        raise fetch.HttpStatusError("HTTP 500")
    with pytest.raises(RuntimeError, match="every thread fetch failed"):
        live_monitor.run_cycle(conn, site, lambda n: ListPage(threads=rows if n == 1 else [], current_page=n), broken)


def test_L5_03_a_failed_thread_read_in_the_reply_path_is_a_failure_not_not_applicable(tmp_path):
    path = tmp_path / "r.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    try:
        lid = queued_leak(conn)

        class Broken(FakeSender):
            def fetch(self, url):
                raise fetch.HttpStatusError("HTTP 500")
        r = reply.send_reply(conn, lid, sender=Broken(), sel=MOCK)
        assert not r.sent and r.status == "failed"
        assert conn.execute("SELECT hidden_content_status FROM leaks WHERE id = ?", (lid,)).fetchone()[0] == "failed"
    finally:
        conn.close()
        rate_limiter.configure(None)


def test_L5_04_dashboard_lists_show_the_total_and_reach_every_row(tmp_path):
    path = tmp_path / "d.db"
    db.init_db(path)
    conn = db.connect(path)
    with conn:
        for i in range(230):
            conn.execute("INSERT INTO alerts (alert_type, severity, message, created_at) VALUES ('palestine_leak', 'normal', ?, datetime('now'))", (f"m{i}",))
    conn.close()
    with RunningDashboard(str(path), str(tmp_path), port=0) as d:
        page1 = urllib.request.urlopen(d.url + "/alerts").read().decode()
        page2 = urllib.request.urlopen(d.url + "/alerts?page=2").read().decode()
    assert "Showing 1-200 of 230" in page1 and "Showing 201-230 of 230" in page2
    assert "m0<" in page2 and "m229<" in page1
