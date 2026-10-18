"""Hardening round 2 (e): a hung LLM call never delays stop / KILL flags, and has a total time limit (L4-07 / L4-08)."""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from core import block_detector, config, llm_client
from core.live_monitor import MonitorStop
from core.model_health import ModelHealth

ALLOWED = "nvidia/nemotron-3-super-120b-a12b"


class Hang(BaseHTTPRequestHandler):
    mode = "hang"

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if Hang.mode == "hang":
            time.sleep(30)
        elif Hang.mode == "drip":
            self.send_response(200)
            self.send_header("Content-Length", "100000")
            self.end_headers()
            try:
                for _ in range(100000):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(1)
            except OSError:
                pass
        elif Hang.mode == "huge":
            self.send_response(200)
            self.end_headers()
            try:
                for _ in range(40):
                    self.wfile.write(b"x" * 1_000_000)
            except OSError:
                pass

    log_message = lambda *a: None  # noqa: E731


@pytest.fixture
def proxy():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hang)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1"
    srv.shutdown()


def call(base, tmp_path, **kw):
    return llm_client.call_llm(ALLOWED, [{"role": "user", "content": "x"}], chain=[ALLOWED], base_url=base, sleep=lambda s: None,
                               health=ModelHealth(tmp_path / "h.db"), **kw)


def test_L4_07_a_stop_request_interrupts_a_hung_call_within_a_second_or_two(proxy, tmp_path, monkeypatch):
    Hang.mode = "hang"
    stop = {"now": False}

    def interrupt():
        if stop["now"]:
            raise MonitorStop("stop requested")
    monkeypatch.setattr(llm_client, "INTERRUPT", interrupt)
    threading.Timer(1.0, lambda: stop.update(now=True)).start()
    start = time.time()
    with pytest.raises(MonitorStop):
        call(proxy, tmp_path, timeout=60)
    assert time.time() - start < 5


def test_L4_07_a_kill_flag_interrupts_a_hung_call(proxy, tmp_path):
    Hang.mode = "hang"
    flag = config.DATA_DIR / "KILL_LIVE.flag"
    threading.Timer(1.0, lambda: flag.write_text("x")).start()
    start = time.time()
    try:
        with pytest.raises(block_detector.BlockedError):
            call(proxy, tmp_path, timeout=60)
    finally:
        flag.unlink(missing_ok=True)
    assert time.time() - start < 5


def test_L4_08_a_slow_drip_hits_the_total_limit_not_the_per_read_timeout(proxy, tmp_path):
    Hang.mode = "drip"
    start = time.time()
    with pytest.raises(llm_client.LLMUnavailableError):
        call(proxy, tmp_path, timeout=4, attempts=1)
    assert time.time() - start < 15


def test_L4_08_an_oversized_reply_is_refused(proxy, tmp_path):
    Hang.mode = "huge"
    with pytest.raises(llm_client.LLMContentError):
        call(proxy, tmp_path, timeout=20, attempts=1)


def test_L4_07_the_whole_call_has_a_total_time_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LLM_TOTAL_DEADLINE_S", 0.2)
    calls = []

    def slow_fail(*a):
        calls.append(1)
        time.sleep(0.15)
        raise requests.ConnectionError("down")
    with pytest.raises(llm_client.LLMUnavailableError):
        llm_client.call_llm(ALLOWED, [], chain=[ALLOWED], transport=slow_fail, sleep=lambda s: None, attempts=10, health=ModelHealth(tmp_path / "h.db"))
    assert len(calls) <= 3
