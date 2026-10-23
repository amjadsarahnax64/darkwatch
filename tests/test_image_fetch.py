"""Step 4 (P10-D / P11-C): image caps (3 per real leak, 9 in total) and image_analysis_log.jsonl - all before any ImageAgent run."""
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core import config, db, fetch, image_fetch, request_budget

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
REAL = "https://forum.example/Thread-1"
MOCK = "http://127.0.0.1:8765/Thread-Synthetic-1"


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "i.db"
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def fake(counter=None):
    def fetcher(url):
        if counter is not None:
            counter.append(url)
        if "bad" in url:
            raise fetch.NotAnImage("not an image")
        return PNG + url.encode(), ".png"
    return fetcher


def rows(conn, leak):
    return conn.execute("SELECT image_path FROM leak_images WHERE leak_id = ?", (str(leak),)).fetchall()


def test_a_real_leak_gets_at_most_3_images_and_the_rest_are_logged_as_refused(conn, tmp_path):
    urls = [f"https://forum.example/i/{n}.png" for n in range(5)]
    r = image_fetch.enqueue_images(conn, 1, REAL, urls, data_dir=tmp_path, fetcher=fake())
    assert r == {"enqueued": 3, "refused_cap": 2, "failed": 0} and len(rows(conn, 1)) == 3
    again = image_fetch.enqueue_images(conn, 1, REAL, urls, data_dir=tmp_path, fetcher=fake())
    assert again["enqueued"] == 0 and len(rows(conn, 1)) == 3  # never more than 3 per leak, also across calls
    statuses = [e["status"] for e in image_fetch.read_log(tmp_path)]
    assert statuses.count("enqueued") == 3 and statuses.count("refused_cap_per_leak") >= 2


def test_the_pilot_total_is_9_across_leaks_and_a_refused_image_is_never_downloaded(conn, tmp_path):
    fetched = []
    for leak in range(1, 6):
        image_fetch.enqueue_images(conn, leak, REAL, [f"https://forum.example/{leak}/{n}.png" for n in range(3)], data_dir=tmp_path, fetcher=fake(fetched))
    total = sum(len(rows(conn, leak)) for leak in range(1, 6))
    assert total == config.IMAGE_MAX_TOTAL == 9 and len(fetched) == 9  # leaks 4 and 5 got nothing and nothing was even requested
    assert any(e["status"] == "refused_cap_total_or_leak" for e in image_fetch.read_log(tmp_path))
    assert image_fetch.images_used_total(tmp_path) == 9
    image_fetch.reset_image_total(tmp_path)
    assert image_fetch.images_used_total(tmp_path) == 0


def test_mock_and_synthetic_leaks_are_not_capped(conn, tmp_path):
    r = image_fetch.enqueue_images(conn, 7, MOCK, [f"http://127.0.0.1:8765/i/{n}.png" for n in range(6)], data_dir=tmp_path, fetcher=fake())
    assert r["enqueued"] == 6 and image_fetch.images_used_total(tmp_path) == 0


def test_a_bad_image_does_not_stop_the_others_and_is_logged(conn, tmp_path):
    r = image_fetch.enqueue_images(conn, 2, MOCK, ["http://127.0.0.1:8765/a.png", "http://127.0.0.1:8765/bad.png", "http://127.0.0.1:8765/c.png"],
                                   data_dir=tmp_path, fetcher=fake())
    assert r == {"enqueued": 2, "refused_cap": 0, "failed": 1}
    assert any(e["status"].startswith("download_failed:NotAnImage") for e in image_fetch.read_log(tmp_path))


def test_the_log_has_no_urls_no_bytes_and_no_text_and_files_are_private(conn, tmp_path):
    image_fetch.enqueue_images(conn, 3, REAL, ["https://forum.example/secret-path/photo.png"], data_dir=tmp_path, fetcher=fake())
    text = image_fetch.log_path(tmp_path).read_text()
    assert "secret-path" not in text and "PNG" not in text and "forum.example" not in text
    entry = image_fetch.read_log(tmp_path)[0]
    assert set(entry) == {"ts", "leak_id", "image_ref", "route", "status", "duration_s"} and entry["route"] == "vision_allowlist"
    assert stat.S_IMODE(os.stat(image_fetch.log_path(tmp_path)).st_mode) == 0o600
    saved = next((tmp_path / "images").iterdir())
    assert stat.S_IMODE(os.stat(saved).st_mode) == 0o600 and saved.is_absolute()


def test_route_in_the_log_names_the_real_route(conn, tmp_path, monkeypatch):
    image_fetch.enqueue_images(conn, 4, MOCK, ["http://127.0.0.1:8765/z.png"], data_dir=tmp_path, fetcher=fake())
    assert image_fetch.read_log(tmp_path)[0]["route"] == "vision_allowlist"
    monkeypatch.setenv("DARKWATCH_VISION_ALLOW", "none")
    image_fetch.enqueue_images(conn, 5, MOCK, ["http://127.0.0.1:8765/y.png"], data_dir=tmp_path, fetcher=fake())
    assert image_fetch.read_log(tmp_path)[-1]["route"] == "local_only"


def test_audit_M3_a_non_loopback_image_url_is_capped_even_on_a_loopback_leak(conn, tmp_path):
    urls = [f"https://forum.example/{i}.png" for i in range(5)]
    res = image_fetch.enqueue_images(conn, 6, MOCK, urls, data_dir=tmp_path, fetcher=fake())
    assert res["enqueued"] == 3 and res["refused_cap"] == 2


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        kind = self.path.strip("/")
        body, ctype, status = PNG, "image/png", 200
        if kind == "html":
            body, ctype = b"<html>", "text/html"
        elif kind == "big":
            body = b"0" * (fetch.MAX_IMAGE_BYTES + 10)
        elif kind == "missing":
            status = 404
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    log_message = lambda *a: None  # noqa: E731


def test_the_real_download_accepts_only_small_images(site):
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        with fetch.BrowserSession() as s:
            body, ext = fetch.fetch_image_bytes(base + "/ok.png", session=s, data_dir=site)
            assert body == PNG and ext == ".png"
            for path, exc in (("/html", fetch.NotAnImage), ("/big", (fetch.NotAnImage, fetch.ResponseTooLarge)), ("/missing", fetch.HttpStatusError)):
                with pytest.raises(exc):
                    fetch.fetch_image_bytes(base + path, session=s, data_dir=site)
    finally:
        srv.shutdown()


def test_caps_count_attempts_not_only_successes(conn, tmp_path):
    urls = ["https://forum.example/bad1.png", "https://forum.example/bad2.png", "https://forum.example/ok1.png", "https://forum.example/ok2.png"]
    r = image_fetch.enqueue_images(conn, 11, REAL, urls, data_dir=tmp_path, fetcher=fake())
    assert r == {"enqueued": 1, "refused_cap": 1, "failed": 2}           # 2 failures + 1 success used the 3 attempts; the 4th is refused
    again = image_fetch.enqueue_images(conn, 11, REAL, ["https://forum.example/ok3.png"], data_dir=tmp_path, fetcher=fake())
    assert again["enqueued"] == 0 and image_fetch.images_used_total(tmp_path) == 3


def test_audit_LOW_resetting_the_image_total_also_resets_the_per_leak_attempt_counters(conn, tmp_path):
    image_fetch.enqueue_images(conn, 21, REAL, [f"https://forum.example/{n}.png" for n in range(3)], data_dir=tmp_path, fetcher=fake())
    assert image_fetch.enqueue_images(conn, 21, REAL, ["https://forum.example/x.png"], data_dir=tmp_path, fetcher=fake())["enqueued"] == 0
    image_fetch.reset_image_total(tmp_path)
    assert image_fetch.enqueue_images(conn, 21, REAL, ["https://forum.example/x.png"], data_dir=tmp_path, fetcher=fake())["enqueued"] == 1


def test_reset_image_total_is_refused_while_the_pilot_gate_is_open(conn, tmp_path):
    from core import request_budget, site_guard
    image_fetch.enqueue_images(conn, 31, "https://forum.example/Thread-31", ["https://forum.example/a.png"], data_dir=tmp_path, fetcher=fake())
    used = image_fetch.images_used_total(tmp_path)
    assert used >= 1
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    with pytest.raises(PermissionError, match="gate is open"):
        image_fetch.reset_image_total(tmp_path)
    assert image_fetch.images_used_total(tmp_path) == used and request_budget.total_used(tmp_path, "image_leak:31") >= 1       # nothing was reset
    (tmp_path / site_guard.GATE_FLAG).unlink()
    image_fetch.reset_image_total(tmp_path)
    assert image_fetch.images_used_total(tmp_path) == 0 and request_budget.total_used(tmp_path, "image_leak:31") == 0
