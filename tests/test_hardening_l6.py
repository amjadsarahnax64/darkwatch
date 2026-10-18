"""Hardening review, lens 6 (safety invariants): regression tests for L6-01, L6-01, L6-02, L6-07 (L6-04 has no test: the browser still requests the file, it just never saves it; see the report)."""
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from adapters.darkforums import reply
from core import config, db, fetch, rate_limiter, site_guard
from tests.test_reply import FakeSender, queued_leak, reply_variants  # noqa: F401

FORUM_HOST = "forum.example"
REAL_SEL = {"hidden_content_css": ["div.hidden-lock"], "revealed_content_css": ["div.hidden-content"]}


@pytest.fixture
def gate(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: FORUM_HOST)
    site_guard.write_signed_flag(tmp_path, "PILOT_GATE_OPEN.flag")
    return tmp_path


def test_L6_02_an_open_gate_allows_the_forum_host_only(gate):
    site_guard.check_url_allowed(f"https://{FORUM_HOST}/Forum-Databases", "GET", data_dir=gate)
    site_guard.check_url_allowed("http://127.0.0.1:8765/", "GET", data_dir=gate)
    for url in ("https://evil.example/x", "http://8.8.8.8/", "http://169.254.169.254/latest/meta-data/", f"https://{FORUM_HOST}.evil.example/",
                f"https://{FORUM_HOST}@evil.example/"):
        with pytest.raises(site_guard.RealSiteRefused):
            site_guard.check_url_allowed(url, "POST", data_dir=gate)


def test_L6_02_without_a_configured_forum_host_an_open_gate_allows_nothing_external(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: None)
    site_guard.write_signed_flag(tmp_path, "PILOT_GATE_OPEN.flag")
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(f"https://{FORUM_HOST}/", "GET", data_dir=tmp_path)


def test_L6_07_a_scraped_url_on_another_host_never_gets_a_reply(gate, tmp_path, monkeypatch):
    path = tmp_path / "r.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    try:
        monkeypatch.setattr(config, "ENABLE_AUTO_REPLY", True)
        approved = tmp_path / "approved.yaml"
        from tests.test_reply import OWNER_WORDINGS
        approved.write_text(config.REPLY_VARIANTS_FILE.read_text(encoding="utf-8").replace("approved_by_owner: false", "approved_by_owner: true").replace(
            'approved_sha256: ""', f'approved_sha256: "{reply_variants.wordings_hash(OWNER_WORDINGS)}"'), encoding="utf-8")
        sender = FakeSender()
        bad = queued_leak(conn, url="https://attacker.example/Thread-1")
        r = reply.send_reply(conn, bad, sender=sender, real_sel=REAL_SEL, data_dir=gate, variants_path=approved)
        assert not r.sent and not sender.texts and "forum host" in r.reason
        good = queued_leak(conn, ext="t-6", url=f"https://{FORUM_HOST}/Thread-2")  # control: the forum host does pass this check
        r2 = reply.send_reply(conn, good, sender=sender, real_sel=REAL_SEL, data_dir=gate, variants_path=approved)
        assert r2.sent and sender.texts
    finally:
        conn.close()
        rate_limiter.configure(None)


class _Page(BaseHTTPRequestHandler):
    seen = []
    html = ""

    def do_GET(self):
        _Page.seen.append(self.path)
        body = _Page.html.encode() if self.path == "/" else b"PK-leak-file"
        self.send_response(200)
        self.send_header("Content-Type", "text/html" if self.path == "/" else "application/zip")
        self.end_headers()
        self.wfile.write(body)

    log_message = lambda *a: None  # noqa: E731


def _serve(html):
    _Page.seen, _Page.html = [], html
    srv = HTTPServer(("127.0.0.1", 0), _Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_L6_01_webrtc_cannot_send_udp_from_a_hostile_page(site):
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("127.0.0.1", 0))
    udp.settimeout(4)
    port = udp.getsockname()[1]
    srv = _serve(f"""<html><body><script>
      try {{ const pc = new RTCPeerConnection({{iceServers:[{{urls:'stun:127.0.0.1:{port}'}}]}});
        pc.createDataChannel('x'); pc.createOffer().then(o => pc.setLocalDescription(o)); }} catch (e) {{}}
    </script></body></html>""")
    try:
        fetch.fetch_page(f"http://127.0.0.1:{srv.server_port}/", data_dir=site)
        time.sleep(2)
        with pytest.raises(socket.timeout):
            udp.recvfrom(2048)  # nothing may arrive
    finally:
        srv.shutdown()
        udp.close()
