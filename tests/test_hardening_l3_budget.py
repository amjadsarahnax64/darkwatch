"""Hardening L3 (mutation testing): read budget bookkeeping, backfill reserve, limiter turn reservation. Offline."""
import threading

import pytest

from core import config, rate_limiter, request_budget
from core.monitor_cycle import make_cycle
from tests.test_hardening_l3_flow import PagedSite  # noqa: F401
from tests.test_monitor import FakeSite, env  # noqa: F401


def test_usage_and_windows_are_kept_per_kind(tmp_path):
    # RB13
    request_budget.charge(tmp_path, "read", hour_cap=10, day_cap=10)
    request_budget.charge(tmp_path, "read", hour_cap=10, day_cap=10)
    assert request_budget.usage(tmp_path, "read") == (2, 2)
    assert request_budget.usage(tmp_path, "other") == (0, 0)
    request_budget.charge(tmp_path, "other", hour_cap=1, day_cap=1)  # its own caps: the two reads do not count here
    with pytest.raises(request_budget.BudgetExhausted):
        request_budget.charge(tmp_path, "other", hour_cap=1, day_cap=1)


class ChargingSite(PagedSite):
    """Every request spends one unit of the read budget, like the real limiter does."""

    def __init__(self, pages, tmp, cap):
        super().__init__(pages)
        self.tmp, self.cap = tmp, cap

    def list_source(self, n):
        request_budget.charge(self.tmp, "read", hour_cap=self.cap, day_cap=1000)
        return super().list_source(n)

    def thread_source(self, row):
        request_budget.charge(self.tmp, "read", hour_cap=self.cap, day_cap=1000)
        return super().thread_source(row)


def _seeded(env):
    """Page 1 stored without spending any budget; then a budget-charging site for the cycles under test."""
    conn, site, tmp = env
    seed = PagedSite([[9, 8, 7]])
    make_cycle(conn, site, seed.list_source, seed.thread_source, data_dir=tmp)(lambda: None)
    return conn, site, tmp


def test_backfill_is_skipped_when_less_than_the_reserve_is_left_for_live(env, monkeypatch):
    # MC07: hour cap 6, reserve 5: the live request leaves 5 -> still enough for ONE more... but a prior spend leaves less than the reserve
    conn, site, tmp = _seeded(env)
    monkeypatch.setattr(config, "BACKFILL_HOURLY_RESERVE", 5)
    for _ in range(2):
        request_budget.charge(tmp, "read", hour_cap=6, day_cap=1000)  # 4 of 6 left, i.e. fewer than the reserve once live has read
    site_obj = ChargingSite([[9, 8, 7], [6, 5, 4]], tmp, cap=6)
    summary = make_cycle(conn, site, site_obj.list_source, site_obj.thread_source, data_dir=tmp, hour_cap=6, with_backfill=True)(lambda: None)
    assert summary.get("backfill") == "no budget left after the live reserve" and summary["backfill_pages"] == 0
    # control: with a bigger hour the very same cycle does run the backfill
    roomy = ChargingSite([[9, 8, 7], [6, 5, 4]], tmp, cap=60)
    summary = make_cycle(conn, site, roomy.list_source, roomy.thread_source, data_dir=tmp, hour_cap=60, with_backfill=True)(lambda: None)
    assert "backfill" not in summary and summary["backfill_pages"] >= 1


def test_a_running_backfill_slice_stops_when_the_reserve_for_live_is_reached(env, monkeypatch):
    # MC11: hour cap 10, reserve 8: the backfill may only use what keeps (about) 8 requests free
    conn, site, tmp = _seeded(env)
    monkeypatch.setattr(config, "BACKFILL_HOURLY_RESERVE", 8)
    site_obj = ChargingSite([[9, 8, 7], [6, 5, 4], [3, 2, 1]], tmp, cap=10)
    summary = make_cycle(conn, site, site_obj.list_source, site_obj.thread_source, data_dir=tmp, hour_cap=10, with_backfill=True)(lambda: None)
    assert summary["backfill_pages"] >= 1  # it did run ...
    assert request_budget.remaining_hour(tmp, 10) == 7  # ... and stopped by itself one request below the reserve, instead of draining the hour


def test_concurrent_callers_get_distinct_turns_and_no_lock_errors(tmp_path):
    # RL07: the turn is reserved under an EXCLUSIVE lock; 16 callers x 3 requests must get 48 distinct, consecutive slots (the limiter treats a queue longer than 4 x the longest gap as a clock step, L4-06) and no "database is locked"
    rate_limiter.configure(tmp_path, scale=1.0)
    waits, errors, lock = [], [], threading.Lock()
    barrier = threading.Barrier(16)

    def one():
        barrier.wait()
        for _ in range(3):
            try:
                w = rate_limiter.wait_turn("reply", rng=lambda lo, hi: 1.0, sleep=lambda s: None, now=lambda: 1000.0)
                with lock:
                    waits.append(round(w))
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(type(exc).__name__)
    try:
        threads = [threading.Thread(target=one) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        rate_limiter.configure(None)
    assert not errors and sorted(waits) == list(range(16 * 3))
