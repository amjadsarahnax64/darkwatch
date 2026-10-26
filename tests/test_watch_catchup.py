"""D-103: the two-stage catch-up of --watch sessions. Stage 1 (baseline cycle): up to --catchup rows ABOVE the highest STORED thread id that started within 7 days are fetched and stored (they do not
count against --leaks); stage 2 (later cycles): up to 3 never-seen rows BELOW the floor per cycle whose start date is recent. A row without a readable start date is never fetched by either stage.
Fake sources for the logic (rows carry a start date), real rate limiter for the read accounting, the mock + real runner for one end-to-end run."""
import json
import threading
import time
from datetime import datetime, timedelta

import pytest
import requests

from adapters.darkforums.list_scraper import ListPage, ThreadRow
from core import checkpoints, config, db, dedup, live_monitor, rate_limiter, request_budget
from core.monitor_cycle import catchup_ids, make_cycle, session_stored
from tests.test_monitor import FakeSite
from tests.test_session import rehearse

NOW = datetime(2026, 10, 25, 12, 0, 0)


def day(n):
    """Start date n days before NOW in the list-row format."""
    return (NOW - timedelta(days=n)).strftime("%Y-%m-%d %H:%M:%S")


class DatedSite(FakeSite):
    """FakeSite whose rows carry a start date: ages = {tid: days or None}; ids not listed get an old date."""
    def __init__(self, pages, ages=None):
        super().__init__(pages)
        self.ages = ages or {}

    def list_source(self, n):
        self.calls.append(("list", n))
        ids = self.pages[n - 1] if n <= len(self.pages) else []
        rows = []
        for i in ids:
            age = self.ages.get(i, 400)
            rows.append(ThreadRow(f"t-{i}", str(i), f"http://x/{i}", f"title {i}", views=1, replies=2, started_at=None if age is None else day(age)))
        return ListPage(threads=rows, current_page=n)


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "c.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    site = dedup.ensure_site(conn)
    real = live_monitor.row_age_days
    monkeypatch.setattr(live_monitor, "row_age_days", lambda row, now=None: real(row, NOW))
    yield conn, site, tmp_path
    conn.close()
    rate_limiter.configure(None)


def store(conn, site, tid):
    from adapters.darkforums.thread_scraper import ThreadData as TD
    dedup.store_thread(conn, site, TD(f"t-{tid}", str(tid), f"http://x/{tid}", f"stored {tid}", body_text="body"), None, origin="live")


def cycle(env, fake, catchup=0, max_leaks=5, watch=True, pages=1):
    conn, site, tmp = env
    limits = {"max_leaks": max_leaks, "max_pages": pages, "baseline": 1,       # the session started with ONE live leak in the database (t-100)
               "id": "w1", "watch": watch, "catchup": catchup if watch else 0}
    return make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, session=limits)


def fetched(fake):
    return [c[1] for c in fake.calls if c[0] == "thread"]


def page(*extra, fill_from=60, n=14):
    """A page with `extra` ids first and enough old filler ids (below any stored id) to pass the 10-row baseline minimum."""
    return list(extra) + list(range(fill_from, fill_from - n, -1))


# ---------------------------------------------------------------- date helper
def test_row_age_days_reads_formats_and_refuses_garbage_and_far_future():
    real = live_monitor.row_age_days
    mk = lambda s: ThreadRow("t-1", "1", "u", "t", started_at=s)           # noqa: E731
    assert real(mk("2026-10-24 12:00:00"), NOW) == pytest.approx(1.0)
    assert real(mk("2026-10-24"), NOW) == pytest.approx(1.5)
    assert real(mk("2026-10-25 20:00:00"), NOW) == pytest.approx(-8 / 24)    # a few hours ahead = site clock offset: accepted
    for bad in (None, "", "yesterday", "2026-13-45 10:00:00", "2026-10-30 12:00:00"):
        assert real(mk(bad), NOW) is None
    assert live_monitor.is_recent(mk("2026-10-20 12:00:00"), 7, NOW) and not live_monitor.is_recent(mk("2026-10-10 12:00:00"), 7, NOW)
    assert not live_monitor.is_recent(None, 7, NOW)


# ---------------------------------------------------------------- stage 1
def test_stage_1_takes_any_unstored_recent_row_newest_first_leaves_the_overflow_unseen_and_marks_the_rest_seen(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(120, 118, 115, 112, 110, 99, fill_from=60)], ages={120: 1, 118: 3, 115: 10, 112: None, 110: 2, 99: 1})
    summary = cycle(env, fake, catchup=2)(lambda: None)
    # eligible (unstored, within 7 days), newest start date first, ties by the higher id: 120 (1d), 99 (1d, BELOW the stored maximum: no id condition), 110 (2d), 118 (3d)
    assert fetched(fake) == ["t-120", "t-99"]                                    # the two best-ranked (same start day: higher id first), best first (D-109)
    assert summary["watch"] == "baseline" and summary["catchup_stored"] == 2 and summary["catchup_candidates"] == 4 and summary["catchup_overflow"] == 2
    assert summary["date_unreadable"] == 1 == summary["catchup_undated"] and summary["live_new"] == 0
    seen = set(json.loads(checkpoints.get(conn, "watch_seen:w1")))
    assert {"t-120", "t-99", "t-115", "t-112"} <= seen                           # fetched, too old, unreadable: seen
    assert "t-110" not in seen and "t-118" not in seen                           # the cap overflow stays UNSEEN on purpose
    assert sorted(json.loads(checkpoints.get(conn, "watch_overflow:w1"))) == ["t-110", "t-118"]
    assert len(catchup_ids(conn, "w1")) == 2 and conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0] == 3


def test_the_23_10_case_a_recent_row_below_the_stored_maximum_is_fetched(env):
    conn, site, tmp = env
    store(conn, site, 500)
    fake = DatedSite([page(400, fill_from=60)], ages={400: 0.3})                 # "Today": id 400 < stored maximum 500
    summary = cycle(env, fake, catchup=5)(lambda: None)
    assert fetched(fake) == ["t-400"] and summary["catchup_stored"] == 1 and summary["stored_tid_max"] == 500


def test_overflow_rows_are_picked_up_by_stage_2_in_later_cycles_three_per_cycle_and_the_guard_does_not_skip_them(env):
    conn, site, tmp = env
    store(conn, site, 100)
    ids = [140, 139, 138, 137, 136, 135]                                         # six eligible rows; ids LOWER than the page's newest seen row (floor)
    fake = DatedSite([[300] + ids + list(range(60, 49, -1))], ages={**{i: 1 for i in ids}, 300: 0.1})
    base = cycle(env, fake, catchup=1, max_leaks=20)(lambda: None)
    assert base["catchup_overflow"] == 6 and fetched(fake) == ["t-300"]          # 7 eligible rows, cap 1: the newest start date (t-300) is fetched
    first_seen = set(json.loads(checkpoints.get(conn, "watch_seen:w1")))
    overflow = set(json.loads(checkpoints.get(conn, "watch_overflow:w1")))
    assert overflow == {f"t-{i}" for i in ids} and not (overflow & first_seen)
    got = []
    for _ in range(3):
        fake.calls.clear()
        out = cycle(env, fake, catchup=1, max_leaks=20)(lambda: None)
        got.append(fetched(fake))
        assert out["skipped_bumped"] == 0                                          # the tid guard did NOT skip any of them (they are below the floor 300)
        assert out["overflow_deferred"] == len(overflow - set(sum(got, [])))        # the ones past the cap of 3 are reported as deferred, not as skipped
    assert [len(x) for x in got] == [3, 3, 0] and set(sum(got, [])) == overflow     # 3 per cycle, then the rest; nothing left afterwards
    assert json.loads(checkpoints.get(conn, "watch_overflow:w1")) == []             # stored rows leave the overflow list


def test_overflow_rows_older_than_the_window_are_skipped_not_fetched_and_old_unseen_rows_stay_skipped(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(140, 139, fill_from=60)], ages={140: 1, 139: 1})
    cycle(env, fake, catchup=1, max_leaks=20)(lambda: None)                         # 140 or 139 fetched, the other one is overflow
    left = json.loads(checkpoints.get(conn, "watch_overflow:w1"))
    assert len(left) == 1
    fake.ages[int(left[0][2:])] = 30                                                # the overflow row's start date is now 30 days old
    fake.pages = [[300, 90] + page(140, 139, fill_from=60)]
    fake.ages.update({300: 0.1, 90: 300})
    fake.calls.clear()
    out = cycle(env, fake, catchup=1, max_leaks=20)(lambda: None)
    assert left[0] not in [f for f in fetched(fake)] and "t-90" not in fetched(fake) and "t-300" in fetched(fake)
    assert {left[0], "t-90"} <= set(json.loads(checkpoints.get(conn, "watch_skipped:w1")))


def test_two_list_pages_are_read_every_cycle_and_page_2_rows_are_considered(env):
    conn, site, tmp = env
    store(conn, site, 100)
    p1 = list(range(300, 290, -1))
    p2 = [250] + list(range(60, 51, -1))
    fake = DatedSite([p1, p2], ages={250: 0.5})
    out = cycle(env, fake, catchup=5, pages=2)(lambda: None)
    assert [c for c in fake.calls if c[0] == "list"] == [("list", 1), ("list", 2)]
    assert out["live_pages"] == 2 and "t-250" in fetched(fake)                     # the eligible row sat on page 2
    fake.calls.clear()
    cycle(env, fake, catchup=5, pages=2)(lambda: None)
    assert [c for c in fake.calls if c[0] == "list"] == [("list", 1), ("list", 2)]  # exactly 2 pages again, although page 1 holds only known ids
    assert fetched(fake) == []


def test_each_list_page_and_each_catch_up_thread_is_one_charged_read_with_two_pages(env):
    conn, site, tmp = env
    store(conn, site, 100)
    rate_limiter.configure(tmp, scale=0.0, pilot_cap=50, cap_kind="session:w1")
    fake = ReadingSite([list(range(300, 290, -1)), [250] + list(range(60, 51, -1))], ages={250: 0.5})
    cycle(env, fake, catchup=5, pages=2)(lambda: None)
    assert request_budget.total_used(tmp, "session:w1") == 3                       # 2 list pages + 1 catch-up thread
    cycle(env, fake, catchup=5, pages=2)(lambda: None)
    assert request_budget.total_used(tmp, "session:w1") == 5                       # + 2 list pages
    rate_limiter.configure(None)


def test_stage_1_can_be_switched_off_and_then_the_baseline_fetches_nothing(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(120, 118)], ages={120: 1, 118: 1})
    summary = cycle(env, fake, catchup=0)(lambda: None)
    assert fetched(fake) == [] and summary["catchup_stored"] == 0 and catchup_ids(conn, "w1") == []


def test_a_row_without_a_readable_date_or_older_than_the_window_is_never_a_stage_1_candidate(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(130, 99, 98, fill_from=60)], ages={130: None, 99: 20, 98: 400})
    summary = cycle(env, fake, catchup=5)(lambda: None)
    assert fetched(fake) == [] and summary["catchup_candidates"] == 0 and summary["catchup_undated"] == 1 and summary["date_unreadable"] == 1


def test_catch_up_leaks_do_not_count_against_the_leak_cap_but_new_ones_do(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(120, 118)], ages={120: 1, 118: 1})
    cycle(env, fake, catchup=5, max_leaks=1)(lambda: None)                      # stores 2 catch-up leaks: the cap of 1 is NOT reached
    session = {"baseline": 1, "id": "w1"}                                       # the baseline of the session was 1 stored live leak (t-100)
    assert session_stored(conn, session) == 0
    fake.pages = [[121] + page(120, 118)]
    fake.ages[121] = 0
    with pytest.raises(live_monitor.MonitorDone):                               # ONE new thread reaches the cap of 1
        cycle(env, fake, catchup=5, max_leaks=1)(lambda: None)
    assert session_stored(conn, session) == 1 and fetched(fake)[-1] == "t-121"


def test_a_failed_catch_up_fetch_stops_stage_1_keeps_the_rest_unseen_and_is_retried_later(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(120, 118)], ages={120: 1, 118: 1})
    fake.bad = "t-120"                                                           # the BEST-ranked row is tried first and fails: an abnormal page ends stage 1 (D-107)
    summary = cycle(env, fake, catchup=5)(lambda: None)
    assert summary["catchup_failed"] == ["t-120"] and summary["catchup_stored"] == 0 and summary["stage1_stopped"].startswith("t-120:")
    assert fetched(fake) == ["t-120"]                                            # t-118 was NOT tried
    seen = set(json.loads(checkpoints.get(conn, "watch_seen:w1")))
    assert "t-118" not in seen and "t-120" not in seen and sorted(json.loads(checkpoints.get(conn, "watch_overflow:w1"))) == ["t-118"]
    assert json.loads(checkpoints.get(conn, "watch_retry:w1")) == {"t-120": 1}
    fake.bad = None
    fake.calls.clear()
    out = cycle(env, fake, catchup=5)(lambda: None)
    assert sorted(fetched(fake)) == ["t-118", "t-120"] and out["live_new"] == 2      # the retry takes t-120, stage 2 takes the overflow row t-118


# ---------------------------------------------------------------- stage 2
def baseline_then(env, fake, later_ids, later_ages, catchup=0):
    cycle(env, fake, catchup=catchup)(lambda: None)
    fake.calls.clear()
    fake.pages = [later_ids]
    fake.ages.update(later_ages)


def test_stage_2_fetches_recent_never_seen_rows_below_the_floor_but_not_old_or_undated_ones(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(130, 129, fill_from=60)], ages={130: 400, 129: 400})
    baseline_then(env, fake, [130, 129, 105, 104, 103] + list(range(60, 50, -1)), {105: 2, 104: 20, 103: None})
    summary = cycle(env, fake)(lambda: None)
    assert fetched(fake) == ["t-105"]                                           # below the floor (130) but started 2 days ago; t-104 is 20 days old, t-103 undated
    assert summary["stage2_fetched"] == ["t-105"] and summary["live_new"] == 1 and summary["session_leaks_stored"] == 1
    assert "t-104" in json.loads(checkpoints.get(conn, "watch_skipped:w1")) and "t-103" in json.loads(checkpoints.get(conn, "watch_skipped:w1"))
    assert json.loads(checkpoints.get(conn, "watch_stage2:w1")) == ["t-105"]


def test_stage_2_is_capped_per_cycle_and_the_rest_comes_in_the_next_cycle(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(130, fill_from=60)], ages={130: 400})
    ids = [95, 94, 93, 92, 91]
    baseline_then(env, fake, [130] + ids + list(range(60, 50, -1)), {i: 1 for i in ids})
    cycle(env, fake, max_leaks=20)(lambda: None)
    first = fetched(fake)
    assert len(first) == config.WATCH_STAGE2_MAX_PER_CYCLE == 3
    fake.calls.clear()
    cycle(env, fake, max_leaks=20)(lambda: None)
    assert len(fetched(fake)) == 2 and set(first) | set(fetched(fake)) == {f"t-{i}" for i in ids}


def test_stage_2_stored_threads_count_against_the_leak_cap(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(130, fill_from=60)], ages={130: 400})
    baseline_then(env, fake, [130, 95, 94] + list(range(60, 50, -1)), {95: 1, 94: 1})
    with pytest.raises(live_monitor.MonitorDone):
        cycle(env, fake, max_leaks=2)(lambda: None)
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE source_post_id IN ('t-95', 't-94')").fetchone()[0] == 2


def test_stage_2_is_only_for_watch_sessions(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(130, fill_from=60)], ages={130: 400, 95: 1})
    cycle(env, fake, watch=False, max_leaks=50)(lambda: None)                  # a normal session stores the newest rows at once
    fake.calls.clear()
    fake.pages = [[131, 95] + list(range(60, 50, -1))]
    summary = cycle(env, fake, watch=False, max_leaks=50)(lambda: None)
    assert "stage2_fetched" not in summary and "watch" not in summary


def test_a_bumped_old_thread_with_an_old_start_date_is_still_skipped(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(130, fill_from=60)], ages={130: 400})
    baseline_then(env, fake, [130, 98] + list(range(60, 50, -1)), {98: 300})
    summary = cycle(env, fake)(lambda: None)
    assert fetched(fake) == [] and summary["skipped_bumped"] >= 1 and summary["stage2_fetched"] == []


# ---------------------------------------------------------------- reads are real reads (same wait_turn as fetch_page), caps still bite
class ReadingSite(DatedSite):
    def list_source(self, n):
        rate_limiter.wait_turn("read")
        return super().list_source(n)

    def thread_source(self, row):
        rate_limiter.wait_turn("read")
        return super().thread_source(row)


def test_catch_up_and_stage_2_reads_are_charged_to_the_session_counter_and_the_cap_stops_them(env):
    conn, site, tmp = env
    store(conn, site, 100)
    rate_limiter.configure(tmp, scale=0.0, pilot_cap=3, cap_kind="session:w1")
    fake = ReadingSite([page(120, 118)], ages={120: 1, 118: 1})
    cycle(env, fake, catchup=5)(lambda: None)                                   # 1 list + 2 catch-up threads = 3 reads = the whole cap
    assert request_budget.total_used(tmp, "session:w1") == 3
    fake.pages = [[140] + page(120, 118)]
    fake.ages[140] = 0
    with pytest.raises(request_budget.PilotCapReached):
        cycle(env, fake, catchup=5)(lambda: None)
    assert request_budget.total_used(tmp, "session:w1") == 3                    # nothing above the cap was fetched or counted
    rate_limiter.configure(None)


# ---------------------------------------------------------------- the plan, the arguments, the ceilings
def test_plan_states_the_catch_up_reads_and_warns_when_the_worst_case_exceeds_the_read_cap(capsys, tmp_path):
    from tools import run_session
    import argparse
    ns = argparse.Namespace(minutes=90, leaks=5, reads=40, pages=1, watch=True, interval=None, first_delay_max=None, yes=False, plan=False, allow_relogin=0, catchup=5)
    text = run_session.plan_text(ns, "s1", 0)
    assert "random 8-20 s pause" in text and "FIRST fetch or parse error" in text and "stage 1 catch-up (baseline cycle): up to 5 extra thread reads" in text and "do NOT count against the leak cap" in text and "no condition on the thread id" in text
    assert "stage 2 (later cycles): up to 3 extra thread reads per cycle" in text and "every fetch succeeds: 27" in text and "WARNING" not in text
    ns.reads = 20
    assert "WARNING" in run_session.plan_text(ns, "s1", 0)
    ns.catchup = 0
    assert "stage 1 catch-up: OFF" in run_session.plan_text(ns, "s1", 0)
    ns.watch = False
    assert "catch-up" not in run_session.plan_text(ns, "s1", 0)


def test_run_session_defaults_and_ceiling_for_catchup(tmp_path, capsys):
    from tools import run_session
    base = ["--rehearsal", "--plan", "--data-dir", str(tmp_path), "--db", str(tmp_path / "x.db")]
    run_session.main([*base, "--watch"])
    assert "stage 1 catch-up (baseline cycle): up to 3 extra thread reads" in capsys.readouterr().out         # default for --watch (D-107: 3 for the first run after the block)
    run_session.main([*base])
    assert "catch-up" not in capsys.readouterr().out                                      # not a watch session
    code = run_session.main([*base, "--watch", "--catchup", "11"])
    assert code == 2 and "--catchup must be between 0 and 10" in capsys.readouterr().out
    code = run_session.main([*base, "--catchup", "3"])
    assert code == 2 and "--catchup works only with --watch" in capsys.readouterr().out


def test_run_monitor_refuses_a_catchup_cap_above_the_ceiling(tmp_path, capsys):
    from tools import run_monitor
    assert run_monitor.main(["--start", "--session", "s1", "--session-watch", "--session-max-catchup", "11", "--db", str(tmp_path / "m.db"), "--data-dir", str(tmp_path)]) == 2
    assert "--session-max-catchup must be between 0 and 10" in capsys.readouterr().out


# ---------------------------------------------------------------- end to end: real runner + real Chromium on the mock
@pytest.fixture
def mock_one_page(mock):
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "offset": 0, "total_pages": 1}, timeout=5)
    yield mock
    requests.post(mock.base_url + "/__mock/control", json={"offset": 0, "mode": "normal", "total_pages": 3}, timeout=5)


def test_run_session_watch_end_to_end_with_catch_up(tmp_path, mock_one_page, capsys):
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
                requests.post(mock.base_url + "/__mock/control", json={"offset": 1}, timeout=5)
                return
            time.sleep(0.2)
    t = threading.Thread(target=new_threads_arrive_after_the_baseline, daemon=True)
    t.start()
    code = rehearse(tmp_path, "--watch", "--catchup", "2", "--leaks", "1", "--minutes", "3")
    out = capsys.readouterr().out
    t.join(timeout=5)
    log = requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]
    fetched_threads = [p for m, p in log if m == "GET" and p.startswith("/Thread-Synthetic-")]
    assert code == 0 and "session complete: 1 leaks stored" in out
    assert "المرحلة 1" in out and "انخزن 2" in out and "تسريبات انقرأت: 1/1" in out               # 2 catch-up leaks did not use the cap of 1; the new thread did
    assert len(fetched_threads) >= 3


# ---------------------------------------------------------------- audit D-103 follow-ups
def test_catch_up_ids_are_recorded_at_once_even_if_the_baseline_is_killed_after_storing(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(120, 118)], ages={120: 1, 118: 1})

    def killed(_conn, _ids):
        raise live_monitor.MonitorStop("kill flag")
    limits = {"max_leaks": 5, "max_pages": 1, "baseline": 1, "id": "w1", "watch": True, "catchup": 5}
    with pytest.raises(live_monitor.MonitorStop):
        make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp, session=limits, process_new=killed)(lambda: None)
    assert len(catchup_ids(conn, "w1")) == 2                                    # stored AND recorded: they never count against --leaks
    assert checkpoints.get(conn, "watch_seen:w1") is None                       # the baseline did not complete, so it will run again (stored rows are known, the read cap bounds the rest)
    assert session_stored(conn, {"baseline": 1, "id": "w1"}) == 0


def test_a_restart_at_the_leak_cap_does_not_count_catch_up_leaks(tmp_path, monkeypatch, capsys):
    """tools/run_monitor.py's start check: stored = live leaks - baseline - catch-up leaks (audit gap: removing the subtraction survived every test)."""
    from tools import run_monitor
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    site = dedup.ensure_site(conn)
    store(conn, site, 100)
    for tid in (120, 118):
        store(conn, site, tid)
    ids = [r[0] for r in conn.execute("SELECT id FROM leaks WHERE external_id IN ('t-120', 't-118')")]
    checkpoints.set(conn, "session_baseline:s1", 1)
    checkpoints.set(conn, "session_started:s1", f"{time.time():.0f}")
    checkpoints.set(conn, "watch_seen:s1", json.dumps(["t-120", "t-118"]))
    checkpoints.set(conn, "watch_catchup_ids:s1", json.dumps(ids))
    conn.close()
    ran = {}

    class Stub:
        def __init__(self, *a, **k):
            pass

        def install_signal_handlers(self):
            pass

        def run(self, max_cycles=None):
            ran["ran"] = True
            return "finished: stub"
    monkeypatch.setattr(run_monitor.scheduler, "Monitor", Stub)
    argv = ["--start", "--session", "s1", "--session-watch", "--session-max-leaks", "1", "--db", str(path), "--data-dir", str(tmp_path), "--base-url", config.SITE_BASE_URL]
    assert run_monitor.main(argv) == 0 and ran.get("ran")                       # 3 live leaks - baseline 1 - 2 catch-up = 0 < 1: the session may continue
    c2 = db.connect(path)
    checkpoints.set(c2, "watch_catchup_ids:s1", "[]")                           # without the catch-up record the same database IS at the cap (2 >= 1)
    c2.close()
    ran.clear()
    assert run_monitor.main(argv) == 2 and not ran and "is finished" in capsys.readouterr().out


def test_plan_for_two_list_pages_and_catchup_10_states_reads_worst_case_and_the_covering_reads_value():
    from tools import run_session
    import argparse
    ns = argparse.Namespace(minutes=90, leaks=5, reads=40, pages=2, watch=True, interval=None, first_delay_max=None, yes=False, plan=False, allow_relogin=0, catchup=10)
    text = run_session.plan_text(ns, "s1", 0)
    assert "reads per cycle without new threads: 3 (1 session check + 2 list)" in text and "about 40 list rows considered" in text and "2-5 s apart" in text
    assert "expected reads with NO new thread: 9 to 12" in text
    assert "worst-case reads if every candidate exists and every fetch succeeds: 40 (read cap 40; a --reads of 40 covers it)" in text and "NOT in this figure" in text and "WARNING" not in text
    ns.minutes = 120
    long_text = run_session.plan_text(ns, "s1", 0)
    assert "every fetch succeeds: 54" in long_text and "WARNING: above the read cap: raise --reads to at least 54" in long_text
    ns.reads = 54
    assert "WARNING" not in run_session.plan_text(ns, "s1", 0)


# ---------------------------------------------------------------- audit D-105 follow-ups
def test_a_row_on_both_pages_is_one_candidate_and_fetched_once(env):
    conn, site, tmp = env
    store(conn, site, 100)
    p1 = list(range(300, 290, -1))
    p2 = [250] + list(range(60, 51, -1)) + [300]                                # t-300 also appears on page 2 (a bump moved it between the two reads)
    fake = DatedSite([p1, p2], ages={250: 0.5, 300: 0.2})
    out = cycle(env, fake, catchup=5, pages=2)(lambda: None)
    assert fetched(fake).count("t-300") == 1 and out["catchup_stored"] == 2


def test_a_short_first_page_is_refused_even_if_page_2_fills_it_up(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([list(range(300, 296, -1)), list(range(60, 40, -1))])        # page 1: 4 rows (< 10), page 2: 20 rows
    with pytest.raises(ValueError, match="only 4 rows on list page 1"):
        cycle(env, fake, catchup=5, pages=2)(lambda: None)
    assert fetched(fake) == []


def test_a_thread_whose_retries_are_used_up_is_given_up_not_retried_by_stage_2_or_overflow(env):
    conn, site, tmp = env
    store(conn, site, 100)
    ids = [140, 139]
    fake = DatedSite([[300] + ids + list(range(60, 49, -1))], ages={**{i: 1 for i in ids}, 300: 0.1})
    fake.bad = "t-140"
    cycle(env, fake, catchup=1, max_leaks=20)(lambda: None)                        # baseline: t-300 fetched; 140/139 are overflow
    attempts = 0
    for i in range(6):
        fake.calls.clear()
        fake.pages = [[400 + i, 300] + ids + list(range(60, 49, -1))]                 # a fresh healthy thread each cycle: the cycle itself is never 'all fetches failed'
        fake.ages[400 + i] = 0.1
        cycle(env, fake, catchup=1, max_leaks=20)(lambda: None)
        attempts += fetched(fake).count("t-140")
    assert attempts == 3                                                             # exactly the 3 attempts of the retry rule, then given up (no read per cycle for ever)
    assert "t-140" in json.loads(checkpoints.get(conn, "watch_skipped:w1"))
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE source_post_id = 't-139'").fetchone()[0] == 1       # the healthy overflow row was still taken


# ---------------------------------------------------------------- D-107: accounting when the stage 1 loop is cut short, pacing, abnormal page
def test_a_block_inside_stage_1_keeps_the_ids_the_progress_and_the_run_numbers(env):
    from core.block_detector import BlockedError
    from tools import run_session
    conn, site, tmp = env
    store(conn, site, 100)
    ids = [140, 139, 138, 137, 136]
    fake = DatedSite([page(*ids, fill_from=60)], ages={i: 1 for i in ids})
    calls = {"n": 0}
    orig = fake.thread_source

    def blocking(row):
        calls["n"] += 1
        if calls["n"] == 3:
            raise BlockedError("challenge_or_block_page")                         # the 3rd stage 1 read hits a block
        return orig(row)
    limits = {"max_leaks": 5, "max_pages": 1, "baseline": 1, "id": "w1", "watch": True, "catchup": 5}
    with pytest.raises(BlockedError):
        make_cycle(conn, site, fake.list_source, blocking, data_dir=tmp, session=limits)(lambda: None)
    assert len(catchup_ids(conn, "w1")) == 2                                      # the two leaks stored BEFORE the block are recorded
    assert json.loads(checkpoints.get(conn, "watch_stage1:w1")) == {"planned": 5, "done": 2, "stopped": ""}
    assert checkpoints.get(conn, "watch_seen:w1") is None
    run = conn.execute("SELECT status, leaks_new FROM scrape_runs ORDER BY id DESC LIMIT 1").fetchone()
    assert (run[0], run[1]) == ("halted_block", 2)                                # leaks_new filled from the real rows, not NULL
    assert session_stored(conn, {"baseline": 1, "id": "w1"}) == 0                 # they do not count against --leaks
    n = run_session._db_numbers(str(tmp / "c.db"), "w1", 0)
    assert (n["stored_session"], n["analysed_session"], n["stored_unanalysed"], n["catchup"], n["leaks"]) == (2, 0, 2, 2, 0)
    assert n["stage1_cut"].startswith("2 من 5")


def test_stage_1_pauses_between_thread_reads_only_and_honours_the_guard_during_the_pause(env):
    conn, site, tmp = env
    store(conn, site, 100)
    ids = [140, 139, 138]
    fake = DatedSite([page(*ids, fill_from=60)], ages={i: 1 for i in ids})
    now = {"t": 1000.0}
    slept = []

    def sleeper(sec):
        slept.append(sec)
        now["t"] += sec
    out = live_monitor.run_cycle(conn, site, fake.list_source, fake.thread_source, baseline_key="watch_seen:w1", catchup_max=5, thread_source_unused=None,
                                 catchup_delay=(8, 20), rng=lambda lo, hi: 10.0, sleeper=sleeper, clock=lambda: now["t"])
    assert out.stored == 3 and fetched(fake) == ["t-140", "t-139", "t-138"]
    assert sum(slept) == pytest.approx(20.0) and max(slept) <= 0.5               # 3 reads = 2 pauses of 10 s, in 0.5 s slices; none before the first read
    # a guard that raises during a pause (kill flag / time limit) ends it at once
    fake2 = DatedSite([page(150, 149, fill_from=60)], ages={150: 1, 149: 1})
    state = {"n": 0}

    def guard():
        state["n"] += 1
        if state["n"] > 6:
            raise live_monitor.MonitorStop("kill flag")
    with pytest.raises(live_monitor.MonitorStop):
        live_monitor.run_cycle(conn, site, fake2.list_source, fake2.thread_source, baseline_key="watch_seen:w2", catchup_max=5, guard=guard,
                               catchup_delay=(8, 20), rng=lambda lo, hi: 10.0, sleeper=sleeper, clock=lambda: now["t"])
    assert fetched(fake2).count("t-149") <= 1


def test_a_failing_stage_1_record_does_not_abort_the_cycle_after_the_leak_is_stored(env, monkeypatch):
    import sqlite3
    conn, site, tmp = env
    store(conn, site, 100)
    fake = DatedSite([page(140, 139, fill_from=60)], ages={140: 1, 139: 1})
    real_set = checkpoints.set
    failures = {"n": 0}

    def flaky(c, key, value):
        if key.startswith("watch_catchup_ids") and failures["n"] < 2:           # the two per-leak records fail (disk I/O error)
            failures["n"] += 1
            raise sqlite3.OperationalError("disk I/O error")
        return real_set(c, key, value)
    monkeypatch.setattr(checkpoints, "set", flaky)
    out = cycle(env, fake, catchup=5)(lambda: None)
    assert failures["n"] == 2 and out["live_errors"] == 2                          # reported as errors, not fatal
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks WHERE source_post_id IN ('t-139', 't-140')").fetchone()[0] == 2        # both stored, the cycle did not die
    assert len(catchup_ids(conn, "w1")) == 2                                      # and the end-of-cycle record (union) still registered them
