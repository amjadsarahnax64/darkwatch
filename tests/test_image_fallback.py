"""D-062: an image whose retry budget is used up is never lost: local-only finish, or a durable 'not analysed' Needs-attention item. Scripted pseudo results only (no real worker here;
the real worker run is in tools/image_agent_e2e3.py)."""
import pytest

from core import config, image_fallback, image_results
from tests.test_image_results import add_image, conn, review  # noqa: F401


def add_with_attempts(conn, attempts, image_path=None, **kw):
    """A leak_images row created by a plain INSERT already carrying its attempts (the build never rewrites agent columns)."""
    kw = {"status": "failed", "reason": "x", "retryable": 1, **kw}
    cur = conn.execute("INSERT INTO leak_images (leak_id, found_in, image_path, discovered_at, status, reason, retryable, attempts, analyzed_at) VALUES ('1','visible',?,1.0,?,?,?,?,100.0)",
                       (image_path or f"/tmp/a{conn.execute('SELECT COUNT(*) FROM leak_images').fetchone()[0]}.png", kw["status"], kw["reason"], kw["retryable"], attempts))
    conn.commit()
    return cur.lastrowid


def exhausted_row(conn, **kw):
    img = add_with_attempts(conn, 3, reason=kw.pop("reason", "strict:primary_read_failed:timeout"), **kw)
    return img


def test_exhausted_detection(conn):
    still = add_with_attempts(conn, 2)
    done = exhausted_row(conn)
    parked = add_image(conn, status="failed", reason="max_attempts_exceeded", retryable=0, classification=None)
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM leak_images")}
    assert not image_fallback.exhausted(rows[still]) and image_fallback.exhausted(rows[done]) and image_fallback.exhausted(rows[parked])
    sane = add_image(conn, status="failed", reason="sanitize_failed:x", retryable=0, classification=None)
    assert not image_fallback.exhausted(conn.execute("SELECT * FROM leak_images WHERE id = ?", (sane,)).fetchone())


def test_a_retry_that_is_still_open_is_not_touched(conn, monkeypatch):
    monkeypatch.setattr(image_fallback, "local_finish", lambda *a, **k: pytest.fail("must not run"))
    img = add_with_attempts(conn, 1, reason="strict:primary_read_failed:402")
    image_results.process_images(conn)
    assert review(conn, img)["status"] == "retryable"


def test_exhausted_image_finished_by_local_only_is_analysed_with_links_and_a_signal(conn, monkeypatch):
    img = exhausted_row(conn)

    def fake(c, rows, **k):
        return {r["id"]: image_fallback._pseudo(r, status="success", reason="local_only:no_model_used", retryable=0, classification="data_sample",
                                                 extracted_text="IBAN PS92PALS000000000400123456780 see http://f.example.invalid/x", vision_text="", palestine_signal=0) for r in rows}
    monkeypatch.setattr(image_fallback, "local_finish", fake)
    image_results.process_images(conn)
    r = review(conn, img)
    assert r["status"] == "analysed" and "local_only_fallback" in r["signals"] and r["urls_enqueued"] == 1


def test_weak_local_text_is_unreadable_with_attention_never_a_negative(conn, monkeypatch):
    img = exhausted_row(conn)
    monkeypatch.setattr(image_fallback, "local_finish", lambda c, rows, **k: {r["id"]: image_fallback._pseudo(r, status="failed", reason="unreadable:local_only:weak_text", retryable=0,
                                                                                                         classification=None, extracted_text="ab") for r in rows})
    image_results.process_images(conn)
    assert review(conn, img)["status"] == "unreadable"
    assert conn.execute("SELECT needs_manual_attention FROM leaks WHERE id=1").fetchone()[0] == 1


def test_when_even_local_only_is_impossible_the_image_is_surfaced_as_not_analysed(conn, monkeypatch):
    img = exhausted_row(conn)
    parked = add_image(conn, status="failed", reason="max_attempts_exceeded", retryable=0, classification=None)
    monkeypatch.setattr(image_fallback.agent_runner, "local_only_installed", lambda: False)
    image_results.process_images(conn)
    for i in (img, parked):
        r = review(conn, i)
        assert r["status"] == "unreadable" and "not_analysed:local_only_mode_not_installed" in r["signals"]
    note = conn.execute("SELECT reply_note FROM leaks WHERE id=1").fetchone()[0]
    assert "NOT ANALYSED" in note and conn.execute("SELECT needs_manual_attention FROM leaks WHERE id=1").fetchone()[0] == 1


def test_a_real_image_with_a_closed_gate_is_surfaced_not_processed(conn, tmp_path, monkeypatch):
    img = exhausted_row(conn)
    conn.execute("UPDATE leaks SET raw_url = 'https://forum.example.invalid/Thread-1' WHERE id = 1")
    conn.commit()
    monkeypatch.setattr(image_fallback.agent_runner, "local_only_installed", lambda: True)
    monkeypatch.setattr(image_fallback.config, "DATA_DIR", tmp_path)
    called = []
    monkeypatch.setattr(image_fallback.agent_runner, "run_worker", lambda *a, **k: called.append(1))
    image_results.process_images(conn)
    assert not called and "not_analysed:gate_closed_for_real_image" in review(conn, img)["signals"]


def test_worker_crash_or_exception_is_surfaced(conn, monkeypatch):
    img = exhausted_row(conn)
    monkeypatch.setattr(image_fallback.agent_runner, "local_only_installed", lambda: True)

    def boom(*a, **k):
        raise OSError("worker died")
    monkeypatch.setattr(image_fallback.agent_runner, "run_worker", boom)
    image_results.process_images(conn)
    assert "not_analysed:local_only_error:OSError" in review(conn, img)["signals"]


def test_the_dashboard_list_shows_not_analysed_images(conn, tmp_path, monkeypatch):
    exhausted_row(conn)
    monkeypatch.setattr(image_fallback.agent_runner, "local_only_installed", lambda: False)
    image_results.process_images(conn)
    rows = conn.execute("SELECT image_id, leak_id, status, signals FROM image_review WHERE status = 'unreadable'").fetchall()
    assert len(rows) == 1 and "not_analysed" in rows[0]["signals"]


def test_real_local_only_worker_on_a_scratch_db_reads_a_synthetic_image(conn, tmp_path, monkeypatch):
    """The REAL patched image worker, local-only, no model: Tesseract text comes back, the main leak_images row is untouched."""
    from PIL import Image, ImageDraw, ImageFont
    if not image_fallback.agent_runner.local_only_installed():
        pytest.skip("agent patch 3 not applied")
    png = tmp_path / "x.png"
    img = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(img).text((20, 60), "Customer list 0599555101 layla.h@example-mail.test", fill="black", font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34))
    img.save(png)
    i = add_with_attempts(conn, 3, image_path=str(png), reason="strict:x")
    monkeypatch.setattr(image_fallback.config, "DATA_DIR", tmp_path)
    before = tuple(conn.execute("SELECT status, reason, retryable, attempts FROM leak_images WHERE id = ?", (i,)).fetchone())
    image_results.process_images(conn)
    r = review(conn, i)
    assert r["status"] == "analysed" and "local_only_fallback" in r["signals"], dict(r)
    assert tuple(conn.execute("SELECT status, reason, retryable, attempts FROM leak_images WHERE id = ?", (i,)).fetchone()) == before
