"""Hardening L3 (mutation testing): login outcomes, backfill fatal handling/origin/kill switch, dedup immutability, live-monitor stop handling."""
import pytest

from adapters.darkforums import auth
from adapters.darkforums.thread_scraper import ThreadData
from core import backfill, block_detector, config, dedup, fetch, live_monitor
from core.request_budget import BudgetExhausted
from core.site_guard import RealSiteRefused
from tests.test_monitor import FakeSite, env  # noqa: F401


# ---------------------------------------------------------------- login ---------------------------------------------------------------
def _fake_login_pages(post_html):
    def fake(url, **kw):
        html = post_html if kw.get("method") == "POST" else "<html><form></form></html>"
        return fetch.FetchResult(200, url, url, html)
    return fake


def test_rejected_credentials_are_reported_as_such_and_never_retried(site, mock, tmp_path, monkeypatch):
    # AU06: the page says "Invalid username or password": that is NOT an "unexpected page"
    monkeypatch.setattr(fetch, "fetch_page", _fake_login_pages("<div class='error'>Invalid username or password.</div>"))
    sent = []
    with pytest.raises(auth.LoginNeedsManual, match="credentials rejected"):
        auth.login(str(tmp_path / "s.json"), data_dir=site, notify=sent.append, sleep=lambda s: None)
    assert len(sent) == 1 and "credentials rejected" in sent[0]


def test_a_login_reply_without_the_logged_in_marker_saves_no_session(site, mock, tmp_path, monkeypatch):
    # AU08
    monkeypatch.setattr(fetch, "fetch_page", _fake_login_pages("<html><body>welcome, stranger</body></html>"))
    path = tmp_path / "s.json"
    with pytest.raises(auth.LoginNeedsManual, match="unexpected page"):
        auth.login(str(path), data_dir=site, notify=lambda m: None, sleep=lambda s: None)
    assert not path.exists()


@pytest.mark.parametrize("exc", [RealSiteRefused("host"), BudgetExhausted("hour", 3), block_detector.BlockedError("captcha")])
def test_login_does_not_retry_on_a_refusal_a_budget_stop_or_a_block(site, tmp_path, monkeypatch, exc):
    # AU02, AU04, AU05
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise exc
    monkeypatch.setattr(fetch, "fetch_page", boom)
    with pytest.raises(type(exc)):
        auth.login(str(tmp_path / "s.json"), data_dir=site, notify=lambda m: None, sleep=lambda s: None)
    assert len(calls) == 1


# ---------------------------------------------------------------- backfill --------------------------------------------------------------
def _threads(n):
    return [ThreadData(f"t-{i}", str(i), f"http://x/{i}", f"title {i}", body_text=f"body {i}") for i in range(n)]


class BackfillSite(FakeSite):
    def list_source(self, n):
        page = super().list_source(n)
        page.total_pages = len(self.pages)
        return page


def test_backfill_propagates_a_budget_stop_and_marks_nothing_as_a_failed_page(env):
    # BF03
    conn, site, _ = env

    def budget(page):
        raise BudgetExhausted("hour", 10)
    with pytest.raises(BudgetExhausted):
        backfill.run_backfill(conn, site, budget, budget)
    assert backfill.checkpoints.get(conn, backfill.FAILED_KEY, "[]") in ("[]", None)


def test_backfilled_leaks_are_stored_with_origin_backfill(env):
    # BF11
    conn, site, _ = env
    fake = BackfillSite([[3, 2, 1]])
    backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert {r[0] for r in conn.execute("SELECT DISTINCT origin FROM leaks")} == {"backfill"}
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 3


def test_the_backfill_kill_switch_is_checked_before_every_thread(env, tmp_path, monkeypatch):
    # BF12: a flag that appears in the middle of a page stops at the very next thread
    conn, site, _ = env
    flag = tmp_path / "cfg" / "KILL_BACKFILL.flag"
    flag.parent.mkdir()
    monkeypatch.setitem(config.KILL_SWITCH_FILES, "backfill", flag)
    fake = BackfillSite([[4, 3, 2, 1]])
    original = fake.thread_source

    def thread(row):
        data = original(row)
        flag.write_text("x")  # the owner kills it while the first thread is being read
        return data
    result = backfill.run_backfill(conn, site, fake.list_source, thread)
    assert result.stopped_reason == "kill_switch" and conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 1


# ---------------------------------------------------------------- dedup / live monitor ---------------------------------------------------
def test_storing_the_same_thread_again_never_replaces_the_raw_row(env):
    # DD01: raw_leaks is insert-only (INSERT OR IGNORE); a second sight of the thread changes nothing
    conn, site, _ = env
    first = _threads(1)[0]
    r1 = dedup.store_thread(conn, site, first)
    changed = ThreadData(first.source_post_id, first.tid, first.url, "CHANGED title", body_text="CHANGED body")
    r2 = dedup.store_thread(conn, site, changed)
    assert (r1.status, r2.status) == ("new", "duplicate")
    rows = conn.execute("SELECT id, title_raw, body_text_raw FROM raw_leaks").fetchall()
    assert len(rows) == 1 and rows[0][0] == r1.raw_id and rows[0][1] == "title 0" and rows[0][2] == "body 0"
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 1


def test_a_stop_request_raised_while_reading_a_thread_ends_the_cycle(env):
    # LM10
    conn, site, _ = env
    fake = FakeSite([[2, 1]])

    def stop(row):
        raise live_monitor.MonitorStop("stop requested")
    with pytest.raises(live_monitor.MonitorStop):
        live_monitor.run_cycle(conn, site, fake.list_source, stop)
