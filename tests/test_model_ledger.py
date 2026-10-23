"""D-066: every real call to 8080/8082 is in data/model_calls.jsonl, capped per port and session; fakes are never ledgered. The 'real' ports are patched to a local fake for the tests."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from core import config, llm_client, model_ledger, model_relay
from core.model_health import ModelHealth


class Fake(BaseHTTPRequestHandler):
    content, model = "ok text", "nvidia/nemotron-3-super-120b-a12b"

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        data = json.dumps({"model": Fake.model, "choices": [{"message": {"content": Fake.content}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    log_message = lambda *a: None  # noqa: E731


@pytest.fixture
def real(tmp_path, monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(model_ledger, "REAL_PORTS", (srv.server_port,))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("DARKWATCH_SESSION_ID", "s1")
    monkeypatch.delenv("DARKWATCH_MODEL_CALL_CAP", raising=False)
    yield srv, tmp_path
    srv.shutdown()


def test_only_loopback_real_ports_are_ledgered():
    assert model_ledger.real_port("http://127.0.0.1:8080/v1") == 8080 and model_ledger.real_port("http://127.0.0.1:8082/v1") == 8082
    assert model_ledger.real_port("http://127.0.0.1:9999/v1") is None and model_ledger.real_port("https://example.invalid/v1") is None and model_ledger.real_port("http://example.invalid:" + "8080" + "/v1") is None and model_ledger.real_port("garbage") is None


def test_call_and_result_rows_hold_no_text_and_cap_is_per_port_and_session(real):
    srv, d = real
    p = srv.server_port
    ids = [model_ledger.begin(p, "t", "m1", d) for _ in range(40)]
    model_ledger.end(ids[0], p, "m1", 200, 1.234, d)
    with pytest.raises(model_ledger.ModelCallCapReached):
        model_ledger.begin(p, "t", "m1", d)
    monkey = pytest.MonkeyPatch()
    monkey.setenv("DARKWATCH_SESSION_ID", "s2")                        # a new session starts at zero
    assert model_ledger.begin(p, "t", "m1", d)
    monkey.setenv("DARKWATCH_MODEL_CALL_CAP", "41")
    monkey.setenv("DARKWATCH_SESSION_ID", "s1")
    assert model_ledger.begin(p, "t", "m1", d)                         # raised ONLY by the owner env var
    monkey.undo()
    rows = model_ledger.read(d)
    assert set(rows[0]) == {"event", "id", "ts", "session", "port", "purpose", "requested"} and rows[40]["event"] == "result" and rows[40]["status"] == 200
    assert model_ledger.totals(d)[p]["calls"] == 42 and oct((d / model_ledger.LEDGER_NAME).stat().st_mode & 0o777) == "0o600"


def test_pipeline_http_transport_writes_the_ledger_and_the_cap_makes_call_llm_unavailable(real, monkeypatch):
    srv, d = real
    base = f"http://127.0.0.1:{srv.server_port}/v1"
    monkeypatch.setenv("DARKWATCH_MODEL_CALL_CAP", "2")
    h = ModelHealth(d / "h.db")
    for _ in range(2):
        out = llm_client.call_llm("nvidia/nemotron-3-super-120b-a12b", [{"role": "user", "content": "SECRET LEAK TEXT"}], base_url=base, health=h)
        assert out.model_used == "nvidia/nemotron-3-super-120b-a12b"
    with pytest.raises(llm_client.LLMUnavailableError, match="cap reached"):
        llm_client.call_llm("nvidia/nemotron-3-super-120b-a12b", [], base_url=base, health=h)
    rows = model_ledger.read(d)
    assert len([r for r in rows if r["event"] == "call"]) == 2 and all(r.get("status") == 200 and r.get("returned") for r in rows if r["event"] == "result")
    assert "SECRET" not in (d / model_ledger.LEDGER_NAME).read_text()


def test_a_fake_port_is_never_ledgered(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    with model_ledger.tracked("http://127.0.0.1:59999/v1", "x", "m") as t:
        t.status = 200
    assert not (tmp_path / model_ledger.LEDGER_NAME).exists()


def test_the_agent_relay_ledgers_forwards_and_enforces_the_cap(real, monkeypatch):
    srv, d = real
    url = f"http://127.0.0.1:{srv.server_port}/v1"
    monkeypatch.setenv("DARKWATCH_MODEL_CALL_CAP", "1")
    with model_relay.Relays(url, "http://127.0.0.1:59999/v1", d) as r:
        assert r.vision_url == "http://127.0.0.1:59999/v1"                      # not a real port: untouched
        assert r.text_url != url
        a = requests.post(r.text_url + "/chat/completions", json={"model": "m", "messages": []}, timeout=10)
        b = requests.post(r.text_url + "/chat/completions", json={"model": "m", "messages": []}, timeout=10)
    assert a.status_code == 200 and b.status_code == 503
    rows = model_ledger.read(d)
    assert [x["event"] for x in rows] == ["call", "result"] and rows[0]["purpose"] == "image agent: text classification" and rows[1]["returned"] == "nvidia/nemotron-3-super-120b-a12b"


def test_an_empty_reply_still_records_the_returned_model_name(real, monkeypatch):
    srv, d = real
    monkeypatch.setattr(Fake, "content", "")
    monkeypatch.setattr(Fake, "model", "nvidia/nemotron-3.5-lightning-30b-a3b")
    with pytest.raises(llm_client.EmptyReply):
        llm_client._http_transport(f"http://127.0.0.1:{srv.server_port}/v1", "nvidia/nemotron-3.5-lightning-30b-a3b", [], 10, 10)
    res = [r for r in model_ledger.read(d) if r["event"] == "result"]
    assert res and res[0]["returned"] == "nvidia/nemotron-3.5-lightning-30b-a3b" and res[0]["status"] == 200


def test_the_cap_counts_only_call_events_not_result_rows(real):
    srv, d = real
    p = srv.server_port
    ids = [model_ledger.begin(p, "t", "m", d) for _ in range(39)]
    for i in ids:
        model_ledger.end(i, p, "m", 200, 0.1, d)                         # 39 calls + 39 results = 78 rows
    assert len(model_ledger.read(d)) == 78 and model_ledger.used(p, d) == 39
    last = model_ledger.begin(p, "t", "m", d)                           # the 40th call is still allowed ...
    model_ledger.end(last, p, "m", 200, 0.1, d)
    with pytest.raises(model_ledger.ModelCallCapReached):               # ... the 41st is not
        model_ledger.begin(p, "t", "m", d)
    assert model_ledger.used(p, d) == 40 and model_ledger.totals(d)[p]["calls"] == 40


def test_empty_reply_is_explicit_in_the_ledger_with_or_without_a_model_field(real, monkeypatch):
    srv, d = real
    base = f"http://127.0.0.1:{srv.server_port}/v1"
    monkeypatch.setattr(Fake, "content", "")
    monkeypatch.setattr(Fake, "model", "nvidia/nemotron-3.5-lightning-30b-a3b")
    with pytest.raises(llm_client.EmptyReply):
        llm_client._http_transport(base, "nvidia/nemotron-3.5-lightning-30b-a3b", [], 10, 10)
    monkeypatch.setattr(Fake, "model", None)                            # a reply without any model field
    with pytest.raises(llm_client.EmptyReply):
        llm_client._http_transport(base, "nvidia/nemotron-3.5-lightning-30b-a3b", [], 10, 10)
    monkeypatch.setattr(Fake, "content", "fine")
    monkeypatch.setattr(Fake, "model", "nvidia/nemotron-3.5-lightning-30b-a3b")
    llm_client._http_transport(base, "nvidia/nemotron-3.5-lightning-30b-a3b", [], 10, 10)
    res = [r for r in model_ledger.read(d) if r["event"] == "result"]
    assert [(r["status"], r["returned"], r["outcome"]) for r in res] == [(200, "nvidia/nemotron-3.5-lightning-30b-a3b", "empty_reply"), (200, None, "empty_reply"),
                                                                         (200, "nvidia/nemotron-3.5-lightning-30b-a3b", "ok")]
