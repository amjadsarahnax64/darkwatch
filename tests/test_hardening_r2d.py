"""Hardening round 2 (d): response size cap - gzip bombs, huge pages, compressed answers (L2-06 / L5-08)."""
import gzip
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core import fetch

PAGE = b"<html><head><title>t</title></head><body><p>ok</p></body></html>"


class H(BaseHTTPRequestHandler):
    mode = "ok"

    def do_GET(self):
        mode = H.mode
        if mode == "bomb":  # ~100 KB on the wire, 100 MB when decompressed; sent even though the client asked for identity
            c = zlib.compressobj(9, zlib.DEFLATED, 31)
            data = c.compress(b"<html><body>" + b"A" * (100 * 1024 * 1024)) + c.flush()
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
        elif mode == "huge":
            data = b"<html><body>" + b"A" * (fetch.MAX_RESPONSE_BYTES + 1_000_000)
            self.send_response(200)
        elif mode == "chunked":  # no Content-Length at all: the cap must still hold
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                block = b"A" * 1_000_000
                self.wfile.write(b"c\r\n<html><body>\r\n")
                for _ in range(10):
                    self.wfile.write(f"{len(block):x}\r\n".encode() + block + b"\r\n")
                self.wfile.write(b"0\r\n\r\n")
            except OSError:
                pass
            return
        elif mode == "gz-small":
            data = gzip.compress(PAGE)
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
        else:
            data = PAGE
            self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    log_message = lambda *a: None  # noqa: E731


@pytest.fixture
def server(site):
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    H.mode = "ok"


@pytest.mark.parametrize("mode", ["bomb", "huge", "gz-small", "chunked"])
def test_L2_06_bombs_huge_pages_and_compressed_answers_are_refused_fast(server, site, mode):
    H.mode = mode
    start = time.time()
    with pytest.raises(fetch.ResponseTooLarge):
        fetch.fetch_page(f"http://127.0.0.1:{server.server_port}/", data_dir=site)
    assert time.time() - start < 20


def test_L2_06_a_normal_page_still_works_and_the_browser_survives_a_refusal(server, site):
    H.mode = "bomb"
    with fetch.BrowserSession() as s:
        with pytest.raises(fetch.ResponseTooLarge):
            fetch.fetch_page(f"http://127.0.0.1:{server.server_port}/", session=s, data_dir=site)
        H.mode = "ok"
        r = fetch.fetch_page(f"http://127.0.0.1:{server.server_port}/", session=s, data_dir=site)
    assert r.status == 200 and "ok" in r.html
