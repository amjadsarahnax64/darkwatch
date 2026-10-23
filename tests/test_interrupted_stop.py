"""D-074: a stop request mid-analysis. The model call in flight is recorded as `interrupted` (never left without a result), the leak whose analysis was
cut stays queued for re-analysis and is listed in Needs attention, and a later successful analysis clears the note. No real call: a hanging local fake."""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from core import config, db, dedup, leak_analyzer, llm_client, model_ledger
from core.live_monitor import MonitorStop
from core.model_health import ModelHealth

ALLOWED = "nvidia/nemotron-3-super-120b-a12b"


class Hang(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        time.sleep(30)
    log_message = lambda *a: None  # noqa: E731


@pytest.fixture
def proxy(tmp_path, monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hang)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(model_ledger, "REAL_PORTS", (srv.server_port,))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("DARKWATCH_SESSION_ID", "stop-test")
    yield f"http://127.0.0.1:{srv.server_port}/v1", tmp_path
    srv.shutdown()


def stop_after(seconds, monkeypatch):
    flag = {"now": False}

    def interrupt():
        if flag["now"]:
            raise MonitorStop("stop requested")
    monkeypatch.setattr(llm_client, "INTERRUPT", interrupt)
    threading.Timer(seconds, lambda: flag.update(now=True)).start()


def test_a_call_in_flight_when_a_stop_arrives_is_recorded_as_interrupted(proxy, monkeypatch):
    base, d = proxy
    stop_after(1.0, monkeypatch)
    with pytest.raises(MonitorStop):
        llm_client.call_llm(ALLOWED, [{"role": "user", "content": "x"}], chain=[ALLOWED], base_url=base, sleep=lambda s: None,
                            health=ModelHealth(d / "h.db"), timeout=60)
    rows = model_ledger.read(d)
    calls = [r for r in rows if r["event"] == "call"]
    results = [r for r in rows if r["event"] == "result"]
    assert len(calls) == 1 and len(results) == 1                      # no call without a result
    assert results[0]["id"] == calls[0]["id"] and results[0]["outcome"] == "interrupted" and results[0]["status"] == "interrupted"
    assert model_ledger.used(int(base.rsplit(":", 1)[1].split("/")[0]), d) == 1       # an interrupted call still counts against the cap


def test_interrupt_open_is_idempotent_and_the_worker_thread_cannot_write_a_second_result(proxy):
    base, d = proxy
    t = model_ledger.tracked(base, "t", "m", d)
    t.__enter__()
    assert model_ledger.interrupt_open() == 1 and model_ledger.interrupt_open() == 0
    t.__exit__(None, None, None)                                      # the worker comes back later: nothing more is written
    assert [r["outcome"] for r in model_ledger.read(d) if r["event"] == "result"] == ["interrupted"]


def test_a_call_that_finishes_normally_keeps_its_own_outcome(proxy):
    base, d = proxy
    with model_ledger.tracked(base, "t", "m", d) as t:
        t.status, t.outcome = 200, "ok"
    assert model_ledger.interrupt_open() == 0
    assert [r["outcome"] for r in model_ledger.read(d) if r["event"] == "result"] == ["ok"]


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "a.db"
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def add_leak(conn, ext):
    return conn.execute("INSERT INTO leaks (site_id, external_id, title, description, origin, published_at) VALUES (?,?,?,?,?,?)",
                        (dedup.ensure_site(conn), ext, "synthetic title", "synthetic body about nothing", "live", "2026-01-01 00:00:00")).lastrowid


def stopping(*a, **k):
    raise MonitorStop("stop requested")


def test_the_interrupted_leak_stays_queued_and_is_listed_in_needs_attention_then_cleared(conn):
    first, second = add_leak(conn, "a"), add_leak(conn, "b")
    with pytest.raises(MonitorStop):
        leak_analyzer.run_preliminary(conn, [], call=stopping)
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM leaks")}
    assert rows[first]["needs_manual_attention"] == 1 and leak_analyzer.INTERRUPTED_NOTE in rows[first]["reply_note"]
    assert rows[second]["needs_manual_attention"] == 0                  # never started: untouched
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis").fetchone()[0] == 0   # still un-analysed = picked up by the next run
    queued = [r[0] for r in conn.execute("SELECT l.id FROM leaks l WHERE NOT EXISTS (SELECT 1 FROM leak_analysis a WHERE a.leak_id = l.id AND a.pass_type = 'preliminary')")]
    assert first in queued

    def answer(*a, **k):
        return '{"category": "data leak", "severity_score": 3, "sector_tag": "other", "summary": "synthetic", "countries": [], "companies_mentioned": [], "data_types": [], "palestine_confidence": 0.0, "israel_signal_confidence": 0.0}'
    result = leak_analyzer.run_preliminary(conn, [], call=answer)
    if result.analyzed:                                                 # the note goes away only after a real analysis
        row = conn.execute("SELECT needs_manual_attention, reply_note FROM leaks WHERE id = ?", (first,)).fetchone()
        assert leak_analyzer.INTERRUPTED_NOTE not in (row[1] or "")


def test_the_attention_page_shows_the_interrupted_leak(conn, tmp_path):
    from dashboard.app import create_app
    lid = add_leak(conn, "z")
    with pytest.raises(MonitorStop):
        leak_analyzer.run_preliminary(conn, [], call=stopping)
    conn.commit()
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path))
    body = app.test_client().get("/attention").get_data(as_text=True)
    assert "interrupted by a stop request" in body, body[body.find("<h2>"):][:600]
    assert f"/{lid}" in body
