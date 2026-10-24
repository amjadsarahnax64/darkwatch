"""Stage 2 (D-059): the post-worker layer. Agent rows are created with plain INSERTs (the build never UPDATEs agent columns)."""
import json
import sqlite3

import pytest

from adapters.darkforums.thread_scraper import ThreadData
from core import db, dedup, image_results, reply_filter, watchlist


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "ir.db"
    db.init_db(path)
    c = db.connect(path)
    c.row_factory = sqlite3.Row
    c.execute("INSERT INTO watchlist_terms (term, canonical, aliases_json, term_type, hint_only) VALUES ('Bank of Palestine','Bank of Palestine','[\"bop.ps\"]','bank',0)")
    c.commit()
    site = dedup.ensure_site(c)
    dedup.store_thread(c, site, ThreadData(source_post_id="t-1", tid="1", url="http://127.0.0.1:8765/Thread-1", title="dump", body_text="some leak"))
    yield c
    c.close()


def add_image(conn, leak_id=1, status="success", reason=None, retryable=0, model_text="", ocr_text="", analyzed_at=100.0, classification="data_sample"):
    cur = conn.execute("INSERT INTO leak_images (leak_id, found_in, image_path, discovered_at, status, reason, retryable, classification, extracted_text, vision_text, analyzed_at) "
                       "VALUES (?, 'visible', ?, 1.0, ?, ?, ?, ?, ?, ?, ?)",
                       (str(leak_id), f"/tmp/x{conn.execute('SELECT COUNT(*) FROM leak_images').fetchone()[0]}.png", status, reason, retryable, classification, model_text, ocr_text, analyzed_at))
    conn.commit()
    return cur.lastrowid


def review(conn, image_id):
    return conn.execute("SELECT * FROM image_review WHERE image_id = ?", (image_id,)).fetchone()


def links(conn):
    return [(r["found_in"], r["url"]) for r in conn.execute("SELECT found_in, url FROM leak_links ORDER BY id")]


def test_urls_found_by_any_path_become_quarantined_text_rows_with_origin_and_hash_refs(conn):
    img = add_image(conn, model_text="Download: http://files.example.invalid/leak.zip\nmirror www.mirror.example.invalid/x",
                    ocr_text="contact abcdefghijklmnop.onion/drop and bit.ly/3abc")
    image_results.process_images(conn)
    found = [u for _, u in links(conn)]
    assert "http://files.example.invalid/leak.zip" in found and "www.mirror.example.invalid/x" in found and "abcdefghijklmnop.onion/drop" in found and "bit.ly/3abc" in found
    assert all(f == "visible" for f, _ in links(conn))
    r = review(conn, img)
    assert r["status"] == "analysed" and r["origin"] == "visible" and r["urls_enqueued"] == len(found)
    refs = json.loads(r["url_refs"])
    assert image_results.url_ref("bit.ly/3abc") in refs and "bit.ly" not in r["url_refs"]       # hashes only
    n = len(links(conn))
    image_results.process_images(conn)
    assert len(links(conn)) == n                                                                # idempotent: nothing is enqueued twice


def test_malformed_and_credentialed_urls_are_not_enqueued_and_nothing_is_opened(conn):
    add_image(conn, model_text="http://user:pw@evil.example.invalid/x http:// ftp://nope.example.invalid " + "http://a.example.invalid/" + "z" * 5000)
    image_results.process_images(conn)
    assert all("@" not in u and len(u) < 2100 for _, u in links(conn))


def test_unreadable_image_is_status_unreadable_needs_attention_and_never_a_negative(conn):
    conn.execute("UPDATE leaks SET hidden_content_status = 'queued', reply_layer = 'b_palestine' WHERE id = 1")
    conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, geo_classification, palestine_confidence, analyzed_at) VALUES (1, 'preliminary', 'palestine', 0.9, '2026-10-22 00:00:00')")
    conn.commit()
    img = add_image(conn, status="failed", reason="unreadable:first:low_confidence:0.40;second:placeholders:[?]", retryable=0, classification=None,
                    model_text="IBAN PS92PALS000000000400123456780 Bank of Palestine")
    out = image_results.process_images(conn)
    assert out["unreadable"] == 1 and review(conn, img)["status"] == "unreadable"
    leak = conn.execute("SELECT * FROM leaks WHERE id = 1").fetchone()
    assert leak["needs_manual_attention"] == 1 and "NOT a negative" in leak["reply_note"]
    assert leak["hidden_content_status"] == "queued" and leak["reply_layer"] == "b_palestine"                  # nothing was lowered
    assert conn.execute("SELECT geo_classification FROM leak_analysis").fetchone()[0] == "palestine"


def test_evidence_in_the_union_upgrades_an_archived_leak_and_flags_it_but_never_lowers(conn, monkeypatch):
    monkeypatch.setattr(image_results, "IMAGE_EVIDENCE_CAN_QUEUE", True)    # only when the owner decides so (audit M3)
    conn.execute("UPDATE leaks SET hidden_content_status = ? WHERE id = 1", (reply_filter.ARCHIVED,))
    conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, geo_classification, palestine_confidence, analyzed_at) VALUES (1, 'preliminary', 'not_applicable', 0.1, '2026-10-22 00:00:00')")
    conn.commit()
    add_image(conn, model_text="[?][?][?]", ocr_text="Customers of Bank of Palestine, domain bop.ps, tel +970 599 123 456")
    image_results.process_images(conn)
    leak = conn.execute("SELECT * FROM leaks WHERE id = 1").fetchone()
    assert leak["hidden_content_status"] == reply_filter.QUEUED and leak["reply_layer"] == "a_confirmed"      # upgraded from archive
    assert leak["needs_manual_attention"] == 1 and "Palestinian evidence" in leak["reply_note"]
    assert conn.execute("SELECT COUNT(*) FROM geo_ambiguous_log WHERE evidence LIKE 'image union evidence%'").fetchone()[0] == 1
    # an image with NO evidence changes nothing; a queued leak is never moved back to archive
    conn.execute("UPDATE leaks SET needs_manual_attention = 0, reply_note = NULL WHERE id = 1")
    conn.commit()
    add_image(conn, model_text="cat picture caption", analyzed_at=200.0)
    image_results.process_images(conn)
    leak = conn.execute("SELECT * FROM leaks WHERE id = 1").fetchone()
    assert leak["hidden_content_status"] == reply_filter.QUEUED and leak["needs_manual_attention"] == 0


def test_strong_disagreement_between_model_and_tesseract_is_flagged(conn):
    a = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima"
    b = "zzz yyy xxx www vvv uuu ttt sss rrr qqq ppp ooo nnn mmm lll"
    img = add_image(conn, model_text=a, ocr_text=b)
    image_results.process_images(conn)
    r = review(conn, img)
    assert r["disagreement"] is not None and r["disagreement"] > 0.4 and "disagrees_with_tesseract" in r["signals"]
    assert conn.execute("SELECT needs_manual_attention FROM leaks WHERE id = 1").fetchone()[0] == 1
    img2 = add_image(conn, model_text=a, ocr_text=a, analyzed_at=101.0)
    image_results.process_images(conn)
    assert review(conn, img2)["disagreement"] == 0.0 and "disagrees" not in review(conn, img2)["signals"]


def test_union_adds_only_the_tesseract_lines_the_model_text_lacks():
    u = image_results.union_text("name | phone\nAhmad | 0599123456", "name | phone\nAhmad | 0599123456\nIBAN PS92PALS000000000400123456780")
    assert "IBAN PS92" in u and u.count("0599123456") == 1
    assert image_results.union_text("abc", "") == "abc" and image_results.union_text("", "xyz line one") == "xyz line one"


def test_retryable_images_get_no_attention_rejected_ones_do_and_all_are_reprocessed_when_the_agent_row_changes(conn):
    a = add_image(conn, status="failed", reason="strict:primary_read_failed:402", retryable=1, classification=None)
    b = add_image(conn, status="failed", reason="sanitize_failed:corrupt_or_invalid:OSError", retryable=0, classification=None)
    out = image_results.process_images(conn)
    assert out["retryable"] == 1 and out["rejected"] == 1
    assert conn.execute("SELECT needs_manual_attention FROM leaks WHERE id = 1").fetchone()[0] == 1       # the rejected one (audit M4); the retryable one adds nothing
    assert "image %d" % a not in (conn.execute("SELECT reply_note FROM leaks WHERE id = 1").fetchone()[0] or "")
    assert image_results.process_images(conn) == {"analysed": 0, "unreadable": 0, "retryable": 0, "rejected": 0}     # nothing new
    conn.execute("INSERT INTO leak_images (leak_id, found_in, image_path, discovered_at) VALUES ('1','visible','/x',1)")                  # a new queued row is not reviewed
    conn.commit()
    assert image_results.process_images(conn)["analysed"] == 0 and review(conn, a)["status"] == "retryable" and review(conn, b)["status"] == "rejected"


def test_this_layer_never_updates_agent_columns():
    import pathlib
    text = (pathlib.Path(image_results.__file__)).read_text().upper()
    needle_sql, needle_fn = "UPDATE " + "LEAK_IMAGES", "UPDATE_WITH_" + "ANALYSIS"   # built from parts so the acceptance grep (G10) does not see them here
    assert needle_sql not in text and needle_fn not in text


def test_run_agents_runs_the_post_worker_layer_after_the_image_worker(tmp_path):
    import subprocess, sys
    from core import config
    path = tmp_path / "darkwatch.db"
    db.init_db(path)
    c = db.connect(path)
    c.close()
    r = subprocess.run([sys.executable, "tools/run_agents.py", "--db", str(path), "--agent", "image", "--once"], cwd=config.ROOT, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and '"image_review"' in r.stdout


def test_by_default_image_text_alone_never_queues_a_reply_only_raises_attention(conn):
    assert image_results.IMAGE_EVIDENCE_CAN_QUEUE is False
    conn.execute("UPDATE leaks SET hidden_content_status = ? WHERE id = 1", (reply_filter.ARCHIVED,))
    conn.commit()
    add_image(conn, model_text="x", ocr_text="Customers of Bank of Palestine, domain bop.ps")
    image_results.process_images(conn)
    leak = conn.execute("SELECT * FROM leaks WHERE id = 1").fetchone()
    assert leak["hidden_content_status"] == reply_filter.ARCHIVED and leak["needs_manual_attention"] == 1


def test_attention_notes_are_appended_never_overwritten(conn):
    conn.execute("UPDATE leaks SET reply_note = 'reply refused: thread locked' WHERE id = 1")
    conn.commit()
    add_image(conn, status="failed", reason="unreadable:first:low_confidence:0.4", classification=None)
    image_results.process_images(conn)
    note = conn.execute("SELECT reply_note FROM leaks WHERE id = 1").fetchone()[0]
    assert note.startswith("reply refused: thread locked") and "could not be read reliably" in note


def test_url_scan_is_bounded_in_time_and_a_unicode_digit_leak_id_does_not_loop_forever(conn):
    import time
    start = time.time()
    image_results.extract_urls("ab." * 140000)
    assert time.time() - start < 2.0
    add_image(conn, leak_id="\u00b2", model_text="hello world text")
    out = image_results.process_images(conn)
    assert out["analysed"] == 1 and image_results.process_images(conn)["analysed"] == 0     # reviewed once, not retried for ever


def test_unreadable_and_disagreeing_images_have_their_own_durable_list_on_the_dashboard(conn, tmp_path):
    import urllib.request
    from dashboard.server import RunningDashboard
    add_image(conn, status="failed", reason="unreadable:first:placeholders:[?]", classification=None)
    image_results.process_images(conn)
    path = str(tmp_path / "ir.db")
    conn.commit()
    with RunningDashboard(str(tmp_path / "ir.db"), str(tmp_path), port=0) as d:
        body = urllib.request.urlopen(d.url + "/attention").read().decode()
    assert "could not be read reliably" in body and "unreadable" in body
