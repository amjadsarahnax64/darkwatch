"""Hardening round 2 (c): the analysis batches stop on BLOCKED / KILL flags (no further leak text is sent)."""
import json

import pytest

from adapters.darkforums.thread_scraper import ThreadData
from core import block_detector, db, dedup, leak_analyzer, palestine_pipeline


def reply():
    return json.dumps({"palestine_confidence": 0.95, "palestine_reasoning": "r", "israel_signal_flag": False, "israel_signal_confidence": 0,
                       "geo_ambiguous": False, "category": "c", "severity_score": 5, "sector_tag": "s", "countries": [], "companies_mentioned": [],
                       "data_types": [], "summary": "s", "evidence": "e", "reply_interest": "high"})


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "a.db"
    db.init_db(path)
    c = db.connect(path)
    site = dedup.ensure_site(c)
    for i in range(6):
        dedup.store_thread(c, site, ThreadData(source_post_id=f"t-{i}", tid=str(i), url=f"http://127.0.0.1:8765/Thread-{i}", title="t", body_text="b"))
    yield c
    c.close()


@pytest.mark.parametrize("flag", ["BLOCKED.flag", "KILL_LIVE.flag", "KILL_ANYTHING.flag"])
def test_L6_15_a_flag_that_appears_during_the_batch_stops_it_before_the_next_leak(conn, tmp_path, flag):
    sent = []

    def call(model, messages, max_tokens=0, **kw):
        sent.append(1)
        if len(sent) == 2:
            (tmp_path / flag).write_text("x")
        return reply() if not messages[0]["content"].startswith("You are an analyst") else "x"
    with pytest.raises(block_detector.BlockedError):
        leak_analyzer.run_preliminary(conn, [], call=call, data_dir=tmp_path)
    assert len([s for s in sent]) <= 3  # the leak in flight, no more after the flag
    n = len(sent)
    with pytest.raises(block_detector.BlockedError):
        leak_analyzer.run_preliminary(conn, [], call=call, data_dir=tmp_path)
    assert len(sent) == n  # a restart sends nothing while the flag exists


def test_L6_15_full_pass_and_deep_retries_also_check_the_flags(conn, tmp_path):
    (tmp_path / "BLOCKED.flag").write_text("x")
    conn.execute("UPDATE leaks SET hidden_content_status = 'revealed'")
    conn.commit()
    sent = []
    with pytest.raises(block_detector.BlockedError):
        leak_analyzer.run_full(conn, [], call=lambda *a, **k: sent.append(1) or reply(), data_dir=tmp_path)
    with pytest.raises(block_detector.BlockedError):
        palestine_pipeline.run_pending(conn, call=lambda *a, **k: sent.append(1) or "x", data_dir=tmp_path)
    assert not sent


def test_L5_14_the_analysis_tool_reports_the_stop_and_exits_2(tmp_path):
    import subprocess
    import sys
    from core import config
    path = tmp_path / "t.db"
    db.init_db(path)
    c = db.connect(path)
    dedup.store_thread(c, dedup.ensure_site(c), ThreadData(source_post_id="t-1", tid="1", url="http://127.0.0.1:8765/T", title="t", body_text="b"))
    c.close()
    (tmp_path / "BLOCKED.flag").write_text("x")
    r = subprocess.run([sys.executable, "tools/run_analysis.py", "--db", str(path)], cwd=config.ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "STOPPED" in r.stdout
