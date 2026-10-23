"""Local ledgering relay for the AGENT workers' model calls (the agents are separate processes whose code we never change): the worker talks to 127.0.0.1:<ephemeral> and this relay
forwards to the real proxy (8080 text / 8082 vision), writes the call to data/model_calls.jsonl and enforces the per-session cap (HTTP 503 beyond it). Loopback only; forwards
POSTs of the OpenAI chat API only; the request path can never change the host. Only used when the target really is a loopback proxy on one of the two real model ports (see model_ledger.REAL_PORTS)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import requests

from core import model_ledger


def _handler(target_root, port, purpose, data_dir):
    class Relay(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            path = self.path if self.path.startswith("/v1/") else "/v1/chat/completions"
            try:
                asked = json.loads(raw).get("model")
            except ValueError:
                asked = None
            try:
                led = model_ledger.tracked(f"http://127.0.0.1:{port}", purpose, asked, data_dir)
                led.__enter__()
            except model_ledger.ModelCallCapReached as exc:
                return self._send(503, json.dumps({"error": str(exc)[:200]}).encode())
            code, data = 504, b"{}"
            try:
                r = requests.post(target_root + path, data=raw, headers={"Content-Type": "application/json"}, timeout=330, allow_redirects=False)
                code, data = r.status_code, r.content
                led.status = code
                try:
                    led.returned = json.loads(data).get("model")
                except (ValueError, AttributeError):
                    pass
            except requests.Timeout:
                led.status = "timeout"
            except requests.RequestException:
                led.status = "connection_error"
            finally:
                led.__exit__(None, None, None)
            self._send(code, data)

        def _send(self, code, data):
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        log_message = lambda *a: None  # noqa: E731
    return Relay


class Relays:
    """with Relays(text_url, vision_url, data_dir) as r: r.text_url / r.vision_url (the originals when they are not real proxies)."""
    def __init__(self, text_url, vision_url, data_dir=None):
        self.data_dir, self.servers = data_dir, []
        self.text_url = self._start(text_url, "image agent: text classification")
        self.vision_url = self._start(vision_url, "image agent: vision")

    def _start(self, url, purpose):
        port = model_ledger.real_port(url)
        if not port:
            return url
        u = urlparse(url)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _handler(f"http://127.0.0.1:{port}", port, purpose, self.data_dir))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        return f"http://127.0.0.1:{srv.server_port}{u.path}"

    def apply(self, env):
        """A copy of a worker env with the real-proxy base URLs replaced by the relays (used by the tools that start agent workers by hand)."""
        env = dict(env)
        if env.get("DARKWATCH_LLM_BASE_URL"):
            env["DARKWATCH_LLM_BASE_URL"] = self.text_url
        if env.get("DARKWATCH_PRIMARY_BASE_URL"):
            env["DARKWATCH_PRIMARY_BASE_URL"] = self.vision_url
        return env

    def __enter__(self):
        return self

    def __exit__(self, *a):
        for s in self.servers:
            s.shutdown()
            s.server_close()
