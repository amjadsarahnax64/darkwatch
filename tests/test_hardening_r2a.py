"""Hardening round 2 (a): leak text only to an allow-listed model, only to a local proxy, no redirects, no resend loop."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core import block_detector, config, db, dedup, leak_analyzer, llm_client
from core.model_health import ModelHealth
from adapters.darkforums.thread_scraper import ThreadData

ALLOWED = "nvidia/nemotron-3-super-120b-a12b"


@pytest.mark.parametrize("returned", [None, "", "   ", 5, ["x"]])
def test_L6_12_an_answer_without_a_usable_model_name_is_a_mismatch(tmp_path, returned):
    with pytest.raises(llm_client.ModelMismatchError):
        llm_client.call_llm(ALLOWED, [], chain=[ALLOWED], transport=lambda *a: ("text", returned), health=ModelHealth(tmp_path / "h.db"))


def test_L6_12_a_bare_string_from_a_transport_is_also_unproven(tmp_path):
    with pytest.raises(llm_client.ModelMismatchError):
        llm_client.call_llm(ALLOWED, [], chain=[ALLOWED], transport=lambda *a: "text", health=ModelHealth(tmp_path / "h.db"))


def test_L6_13_after_a_wrong_model_answer_no_leak_text_is_sent_again(tmp_path):
    sent = []

    def wrong(base, model, msgs, mt, to):
        sent.append(1)
        return "x", "openai/gpt-oss-20b"
    for _ in range(3):
        with pytest.raises((llm_client.ModelMismatchError, block_detector.BlockedError)):  # 1st: the mismatch; then the KILL flag stops it
            llm_client.call_llm(ALLOWED, [{"role": "user", "content": "LEAK"}], chain=[ALLOWED], transport=wrong, sleep=lambda s: None,
                                health=ModelHealth(tmp_path / "h.db"))
    assert len(sent) == 1  # the flag stops every later sensitive call before anything is sent
    assert (config.DATA_DIR / "KILL_LLM_MISMATCH.flag").exists()
    # synthetic text is not affected
    assert llm_client.call_llm(ALLOWED, [], sensitive=False, chain=[ALLOWED], transport=lambda *a: ("ok", "any/model"), health=ModelHealth(tmp_path / "h2.db")) == "ok"


def test_L6_13_a_misrouting_proxy_is_not_resent_every_cycle_by_the_analysis_batch(tmp_path):
    path = tmp_path / "a.db"
    db.init_db(path)
    conn = db.connect(path)
    site = dedup.ensure_site(conn)
    for i in range(8):
        dedup.store_thread(conn, site, ThreadData(source_post_id=f"t-{i}", tid=str(i), url=f"http://127.0.0.1:8765/Thread-{i}", title="t", body_text="b"))
    sent = []

    def wrong(base, model, msgs, mt, to):
        sent.append(1)
        return "{}", "openai/gpt-oss-20b"
    real = llm_client._http_transport
    llm_client._http_transport = wrong
    try:
        for _ in range(3):
            try:
                leak_analyzer.run_preliminary(conn, [])
            except block_detector.BlockedError:
                pass  # the KILL_LLM_MISMATCH flag stops the batch (and the monitor) at once
    finally:
        llm_client._http_transport = real
    assert len(sent) == 1
    conn.close()


def test_L6_14_leak_text_is_never_sent_to_a_non_loopback_proxy(tmp_path):
    sent = []
    with pytest.raises(llm_client.LLMUnavailableError):
        llm_client.call_llm(ALLOWED, [], chain=[ALLOWED], base_url="https://api.external.example/v1",
                            transport=lambda *a: sent.append(1) or ("x", ALLOWED), health=ModelHealth(tmp_path / "h.db"))
    assert not sent


class _Redirector(BaseHTTPRequestHandler):
    seen = {"redirector": 0, "target": 0}

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        _Redirector.seen["redirector"] += 1
        self.send_response(307)
        self.send_header("Location", f"http://127.0.0.1:{self.server.target_port}/v1/chat/completions")
        self.end_headers()

    log_message = lambda *a: None  # noqa: E731


class _Target(BaseHTTPRequestHandler):
    def do_POST(self):
        _Redirector.seen["target"] += 1
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(200)
        self.end_headers()

    log_message = lambda *a: None  # noqa: E731


def test_L6_14_a_307_from_the_proxy_never_forwards_the_body(tmp_path):
    target = HTTPServer(("127.0.0.1", 0), _Target)
    redirector = HTTPServer(("127.0.0.1", 0), _Redirector)
    redirector.target_port = target.server_port
    for srv in (target, redirector):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(llm_client.LLMUnavailableError):
            llm_client.call_llm(ALLOWED, [{"role": "user", "content": "LEAK"}], chain=[ALLOWED], base_url=f"http://127.0.0.1:{redirector.server_port}/v1",
                                sleep=lambda s: None, attempts=1, health=ModelHealth(tmp_path / "h.db"))
    finally:
        target.shutdown()
        redirector.shutdown()
    assert _Redirector.seen["redirector"] >= 1 and _Redirector.seen["target"] == 0
