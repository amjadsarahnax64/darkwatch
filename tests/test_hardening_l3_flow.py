"""Hardening L3 (mutation testing), part 2: pilot / backfill-slice / dedup / scheduler outcome pins. Offline, fake sources."""
import random

import pytest

from adapters.darkforums.thread_scraper import ThreadData
from core import backfill, block_detector, checkpoints, config, dedup, live_monitor, request_budget, scheduler, site_guard
from core.monitor_cycle import make_cycle
from tests.test_monitor import Clock, FakeSite, env as mon_env, make_monitor  # noqa: F401
from tests.test_pilot import Site, env  # noqa: F401  (overrides the fixture name 'env' with the pilot one)


# ---------------------------------------------------------------- monitor_cycle ---------------------------------------------------------
def test_pilot_never_uses_the_gap_frontier_and_records_that_it_is_done(env):
    # MC06, MC13
    conn, site, tmp = env
    checkpoints.set(conn, live_monitor.FRONTIER_KEY, 3)  # an old, unfinished gap walk of a normal live run
    fake = Site(10)
    cycle = make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, pilot=True)
    with pytest.raises(live_monitor.MonitorDone):
        cycle(lambda: None)
    assert [c for c in fake.calls if c[0] == "list"] == [("list", 1)]  # page 3 (the frontier) was never read
    assert str(checkpoints.get(conn, live_monitor.FRONTIER_KEY)) == "3"  # and the pilot did not touch the bookkeeping
    assert checkpoints.get(conn, "pilot_done")


def test_summary_counts_exactly_the_requests_that_were_made(env):
    # MC12
    conn, site, tmp = env
    fake = Site(3)
    summary = make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp)(lambda: None)
    assert summary["requests"] == len(fake.calls) > 3


class PagedSite(FakeSite):
    def list_source(self, n):
        page = super().list_source(n)
        page.total_pages = 3  # the backfill needs to know how far the forum goes
        return page


def _steady(env):
    """Page 1 is stored; the archive (pages 2-3) is still unknown. A live cycle now costs exactly one request."""
    conn, site, tmp = env
    fake = PagedSite([[9, 8, 7]])
    make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp)(lambda: None)
    fake.pages = [[9, 8, 7], [6, 5, 4], [3, 2, 1]]
    fake.calls.clear()
    return conn, site, tmp, fake


def test_a_backfill_slice_uses_exactly_the_configured_number_of_requests(env, monkeypatch):
    # MC08
    monkeypatch.setattr(config, "BACKFILL_SLICE_REQUESTS", 3)
    monkeypatch.setattr(config, "BACKFILL_HOURLY_RESERVE", 0)
    conn, site, tmp, fake = _steady(env)
    summary = make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, with_backfill=True)(lambda: None)
    assert summary["requests"] == 1 + 3, str(summary)  # one live list request + a slice of exactly 3


def test_the_backfill_trial_limit_is_reached_at_exactly_max_pages(env):
    # MC09
    conn, site, tmp, fake = _steady(env)
    checkpoints.set(conn, backfill.CHECKPOINT_KEY, 2)
    summary = make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, with_backfill=True, backfill_max_pages=2)(lambda: None)
    assert summary.get("backfill") == "trial limit reached" and summary["backfill_pages"] == 0 and summary["requests"] == 1


# ---------------------------------------------------------------- dedup ---------------------------------------------------------------
def test_content_hash_ignores_case_whitespace_and_arabic_letter_variants():
    # DD03
    assert dedup.content_hash("Big  LEAK", "Body   text\n") == dedup.content_hash("big leak", "body text")
    assert dedup.content_hash("أحمد", "مدرسة") == dedup.content_hash("احمد", "مدرسه")
    assert dedup.content_hash("a", "b") != dedup.content_hash("a", "c")


def test_ensure_site_is_idempotent(env):
    # DD08
    conn, site, _ = env
    assert dedup.ensure_site(conn) == site == dedup.ensure_site(conn)
    assert conn.execute("SELECT COUNT(*) FROM sites WHERE name = 'darkforums'").fetchone()[0] == 1


def test_store_thread_records_the_origin_of_the_leak(env):
    # DD06: the reply queue ranks live above backfill by this column
    conn, site, _ = env
    t = lambda i: ThreadData(f"t-{i}", str(i), f"http://x/{i}", f"title {i}", body_text=f"body {i}")  # noqa: E731
    dedup.store_thread(conn, site, t(1), origin="backfill")
    dedup.store_thread(conn, site, t(2), origin="live")
    dedup.store_thread(conn, site, t(3))
    origins = dict(conn.execute("SELECT external_id, origin FROM leaks").fetchall())
    assert origins == {"t-1": "backfill", "t-2": "live", "t-3": "live"}


def test_a_thread_stored_by_someone_else_meanwhile_is_a_duplicate_not_a_new_leak(env):
    # LM17: Backfill and the live monitor can race; the loser must count a duplicate and not analyse a leak it did not create
    conn, site, _ = env
    fake = FakeSite([[2, 1]])
    original = fake.thread_source

    def racing(row):
        data = original(row)
        if row.source_post_id == "t-1":
            dedup.store_thread(conn, site, data, origin="backfill")  # the other process wins the race
        return data
    seen = []
    result = live_monitor.run_cycle(conn, site, fake.list_source, racing, process_new=lambda c, ids: seen.append(list(ids)) or len(ids))
    assert (result.stored, result.duplicates) == (1, 1) and len(seen[0]) == 1
    assert conn.execute("SELECT origin FROM leaks WHERE external_id = 't-1'").fetchone()[0] == "backfill"


# ---------------------------------------------------------------- request budget ----------------------------------------------------------
def test_remaining_hour_shrinks_with_every_charge(tmp_path):
    # RB07
    assert request_budget.remaining_hour(tmp_path, hour_cap=5) == 5
    for left in (4, 3):
        request_budget.charge(tmp_path, "read", hour_cap=5, day_cap=50)
        assert request_budget.remaining_hour(tmp_path, hour_cap=5) == left


# ---------------------------------------------------------------- scheduler ----------------------------------------------------------------
def test_jitter_goes_both_ways_around_the_interval():
    # SC10
    delays = [scheduler.next_delay(random.Random(i), interval=1000, jitter=0.2) for i in range(200)]
    assert min(delays) < 900 and max(delays) > 1100 and all(800 <= d <= 1200 for d in delays)


def test_pilot_cap_ends_the_monitor_cleanly_instead_of_waiting_for_the_budget(mon_env):
    # SC06
    conn, _, tmp = mon_env
    calls = []

    def cycle(guard):
        calls.append(1)
        raise request_budget.PilotCapReached(25)
    mon, clock, alerts = make_monitor(tmp, conn, cycle)
    reason = mon.run(max_cycles=5)
    assert len(calls) == 1 and reason.startswith("finished:") and not alerts


@pytest.mark.parametrize("exc, alert", [(site_guard.RealSiteRefused("host"), True), (block_detector.KillFlagError("KILL_REPLY.flag exists"), True)])
def test_a_refusal_or_kill_flag_inside_a_cycle_stops_the_monitor_with_one_alert_and_no_retry(mon_env, exc, alert):
    # SC14, SC19
    conn, _, tmp = mon_env
    calls = []

    def cycle(guard):
        calls.append(1)
        raise exc
    mon, clock, alerts = make_monitor(tmp, conn, cycle)
    reason = mon.run(max_cycles=5)
    assert len(calls) == 1 and reason.startswith("stopped:") and len(alerts) == 1


def test_kill_flag_error_is_a_blocked_error_so_every_fatal_handler_stops_on_it(mon_env):
    # BD21: backfill / live / login / reply all list BlockedError as fatal; a kill flag must never be treated as an item failure
    assert issubclass(block_detector.KillFlagError, block_detector.BlockedError)
    conn, site, _ = mon_env

    def killed(page):
        raise block_detector.KillFlagError("KILL_LIVE.flag exists")
    with pytest.raises(block_detector.KillFlagError):
        backfill.run_backfill(conn, site, killed, killed)
    with pytest.raises(block_detector.KillFlagError):
        live_monitor.run_cycle(conn, site, killed, killed)
