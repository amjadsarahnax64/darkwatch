"""Hardening review, lens 4 (SRE): regression tests for L4-01 .. L4-06."""
import json
import random
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters.darkforums.thread_scraper import ThreadData
from core import agent_db, checkpoints, config, db, dedup, leak_analyzer, llm_client, palestine_pipeline, rate_limiter, reply_filter, scheduler, watchlist


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "s.db"
    db.init_db(path)
    c = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield c
    c.close()
    rate_limiter.configure(None)


def classifier(conf=0.95, severity=9):
    return json.dumps({"palestine_confidence": conf, "palestine_reasoning": "r", "israel_signal_flag": False, "israel_signal_confidence": 0,
                       "geo_ambiguous": False, "category": "c", "severity_score": severity, "sector_tag": "s", "countries": [],
                       "companies_mentioned": [], "data_types": [], "summary": "s", "evidence": "e", "reply_interest": "high"})


def add_leak(conn, ext, title="t", body="b"):
    site = dedup.ensure_site(conn)
    dedup.store_thread(conn, site, ThreadData(source_post_id=ext, tid=ext[2:], url=f"http://127.0.0.1:8765/Thread-{ext}", title=title, body_text=body))
    return conn.execute("SELECT id FROM leaks WHERE external_id = ?", (ext,)).fetchone()[0]


def test_L4_01_a_leak_analysed_but_never_decided_is_decided_by_the_next_run(conn):
    lid = add_leak(conn, "t-1")
    calls = []

    def fake(model, messages, max_tokens=0, **kw):
        calls.append(1)
        if messages[0]["content"].startswith("You are an analyst"):
            raise llm_client.LLMUnavailableError("no deep in this test")
        return classifier()
    real = reply_filter.apply_decision
    reply_filter.apply_decision = lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())  # the process dies before the decision
    try:
        with pytest.raises(KeyboardInterrupt):
            leak_analyzer.run_preliminary(conn, [], call=fake)
    finally:
        reply_filter.apply_decision = real
    assert conn.execute("SELECT hidden_content_status FROM leaks WHERE id = ?", (lid,)).fetchone()[0] == "pending"
    leak_analyzer.run_preliminary(conn, [], call=fake)  # the restart
    assert conn.execute("SELECT hidden_content_status FROM leaks WHERE id = ?", (lid,)).fetchone()[0] != "pending"
    n = len(calls)
    leak_analyzer.run_preliminary(conn, [], call=fake)
    assert len(calls) == n  # decided leaks are not analysed again


def test_L4_02_links_a_killed_process_never_enqueued_are_added_exactly_once(conn):
    site = dedup.ensure_site(conn)
    links = ["http://a.example/1", "http://a.example/2", "http://a.example/3"]
    thread = ThreadData(source_post_id="t-77", tid="77", url="http://127.0.0.1:8765/Thread-77", title="T", body_text="b", links=links)
    real, n = agent_db.enqueue_link, {"i": 0}

    def dies_after_first(*a, **k):
        r = real(*a, **k)
        n["i"] += 1
        if n["i"] == 1:
            raise KeyboardInterrupt  # stands for kill -9 right after the first link
        return r
    agent_db.enqueue_link = dies_after_first
    try:
        with pytest.raises(KeyboardInterrupt):
            dedup.store_thread(conn, site, thread)
    finally:
        agent_db.enqueue_link = real
    count = lambda: conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0]  # noqa: E731
    assert count() == 1
    assert dedup.reconcile_links(conn) == 2 and count() == 3
    assert dedup.reconcile_links(conn) == 0 and count() == 3  # idempotent
    urls = [r[0] for r in conn.execute("SELECT url FROM leak_links ORDER BY id")]
    assert urls == links


def test_L4_02_a_normally_stored_thread_is_marked_complete(conn):
    site = dedup.ensure_site(conn)
    dedup.store_thread(conn, site, ThreadData(source_post_id="t-5", tid="5", url="http://127.0.0.1:8765/T", title="T", body_text="b",
                                              links=["http://a.example/x"]))
    assert dedup.reconcile_links(conn) == 0
    assert conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0] == 1


def test_L4_03_leaks_with_empty_model_answers_do_not_block_the_leaks_behind_them(conn):
    for i in range(1, 4):
        add_leak(conn, f"t-{i}", title="POISON")
    for i in range(4, 8):
        add_leak(conn, f"t-{i}", title="fine")

    def fake(model, messages, max_tokens=0, **kw):
        if "POISON" in messages[-1]["content"]:
            raise llm_client.LLMContentError("all models returned no usable content: m: empty content")
        return classifier(0.1)
    r = leak_analyzer.run_preliminary(conn, [], call=fake)
    assert r.analyzed == 4 and len(r.failed) == 3 and r.stopped_reason != "llm_unavailable"
    for _ in range(2):
        leak_analyzer.run_preliminary(conn, [], call=fake)
    assert conn.execute("SELECT COUNT(*) FROM leaks WHERE needs_manual_attention = 1").fetchone()[0] == 3  # given up after 3, flagged


def test_L4_03_an_all_empty_chain_raises_the_content_error_and_a_real_outage_does_not():
    import requests

    def empty(*a, **k):
        raise llm_client.EmptyReply("empty content")

    class Health:
        def is_available(self, n): return True
        def record_success(self, n): pass
        def record_failure(self, *a, **kw): pass
    with pytest.raises(llm_client.LLMContentError):
        llm_client.call_llm("openai/gpt-oss-120b", [], 10, transport=empty, health=Health(), sleep=lambda s: None, sensitive=False)

    def down(*a, **k):
        raise requests.ConnectionError("refused")
    with pytest.raises(llm_client.LLMUnavailableError) as exc:
        llm_client.call_llm("openai/gpt-oss-120b", [], 10, transport=down, health=Health(), sleep=lambda s: None, sensitive=False, attempts=1)
    assert not isinstance(exc.value, llm_client.LLMContentError)


def test_L4_05_deep_analysis_gives_up_after_three_failures_and_stops_sending_the_text(conn):
    lid = add_leak(conn, "t-9")
    leak_analyzer.run_preliminary(conn, [], call=lambda m, msgs, mt=0, **k: classifier() if not msgs[0]["content"].startswith("You are an analyst") else "prose")
    deep_calls = []

    def fake(model, messages, max_tokens=0, **kw):
        deep_calls.append(1)
        return "not json"
    for _ in range(6):
        palestine_pipeline.run_pending(conn, call=fake)
    assert len(deep_calls) == palestine_pipeline.MAX_DEEP_ATTEMPTS
    assert conn.execute("SELECT needs_manual_attention FROM leaks WHERE id = ?", (lid,)).fetchone()[0] == 1


class FlakyState(scheduler.Monitor):
    pass


def test_L4_04_a_failing_state_database_ends_the_monitor_with_an_alert_and_releases_the_lock(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    c = db.connect(path)
    alerts = []
    real = checkpoints.set
    state = {"full": False}

    def flaky(conn, key, value):
        if state["full"]:
            raise sqlite3.OperationalError("database or disk is full")
        return real(conn, key, value)
    checkpoints.set = flaky
    calls = {"n": 0}

    def sleep(seconds):
        calls["n"] += 1
        if calls["n"] == 3:
            state["full"] = True
    clock = {"t": 1_000_000.0}

    def now():
        clock["t"] += 3
        return clock["t"]
    try:
        m = scheduler.Monitor(Path(tmp_path), c, lambda guard: {"ok": 1}, clock=now, sleep=sleep, rng=random.Random(1), notify=alerts.append,
                              interval=30, first_delay_max=0)
        reason = m.run(max_cycles=50)
    finally:
        checkpoints.set = real
    assert "not writable" in reason and alerts, (reason, alerts)
    assert not scheduler.lock_held(tmp_path)  # release() always ran
    c.close()


def test_L4_06_a_backward_clock_step_does_not_freeze_the_limiter(tmp_path):
    rate_limiter.configure(tmp_path, scale=1.0)
    try:
        t = [1_000_000.0]
        slept = []
        rate_limiter.wait_turn("reply", rng=lambda a, b: 10, sleep=slept.append, now=lambda: t[0])
        t[0] -= 3600  # NTP / WSL resume steps the clock back one hour
        rate_limiter.wait_turn("reply", rng=lambda a, b: 10, sleep=slept.append, now=lambda: t[0])
        assert slept[-1] <= 15
    finally:
        rate_limiter.configure(None)
