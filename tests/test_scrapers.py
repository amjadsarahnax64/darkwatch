import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest
import requests

from adapters.darkforums import auth
from adapters.darkforums.dates import parse_forum_datetime
from adapters.darkforums.list_scraper import parse_list_page, scrape_list_page
from adapters.darkforums.thread_scraper import parse_thread_page, scrape_thread
from core import db, dedup
from tests.mock_forum.server import render_list, render_thread

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 10, 17, 19, 0)
BASE = "http://127.0.0.1:8765/"


# ---- dates (owner: dd-mm-yy, hh:mm AM/PM must be handled) ------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("14-10-26, 02:12 AM", datetime(2026, 10, 14, 2, 12)),
    ("05-07-24, 02:34 PM", datetime(2024, 7, 5, 14, 34)),
    ("14-10-26,  12:05 AM", datetime(2026, 10, 14, 0, 5)),
    ("14-10-26, 12:05 PM", datetime(2026, 10, 14, 12, 5)),
    ("Today, 10:04 AM", datetime(2026, 10, 17, 10, 4)),
    ("Yesterday, 08:00 PM", datetime(2026, 10, 16, 20, 0)),
    ("3 minutes ago", datetime(2026, 10, 17, 18, 57)),
    ("1 hour ago", datetime(2026, 10, 17, 18, 0)),
    ("2 days ago", datetime(2026, 10, 15, 19, 0)),
])
def test_forum_dates(text, expected):
    assert parse_forum_datetime(text, NOW) == expected


@pytest.mark.parametrize("text", ["", None, "placeholder", "31-02-26, 02:12 AM", "99-99-99, 99:99 AM", "REDACTED"])
def test_bad_dates_return_none(text):
    assert parse_forum_datetime(text, NOW) is None


# ---- parsers on committed fixtures (same structure as the real site) -------------------------------
def test_list_parser_real_like_fixture():
    page = parse_list_page((FIX / "real_like" / "list_page.html").read_text(encoding="utf-8"), BASE + "Forum-Databases", NOW)
    assert len(page.threads) == 20 and not page.errors
    assert (page.current_page, page.total_pages) == (1, 116)
    first = page.threads[0]
    assert first.source_post_id == "t-1" and first.url == BASE + "Thread-Synthetic-1" and first.prefix == "DATABASE"
    assert first.title == "Synthetic thread 1" and first.author == "synth1" and first.views == 1001
    assert page.threads[1].prefix == "" and page.threads[2].started_at == "2024-07-05 14:34:00"


def test_list_parser_bad_row_never_stops_the_batch():
    html = (FIX / "real_like" / "list_page.html").read_text(encoding="utf-8")
    html = html.replace("<span class='subject_new' id='tid_3'>", "<span class='broken'>", 1)
    page = parse_list_page(html, BASE, NOW)
    assert len(page.threads) == 19 and len(page.errors) == 1


def test_thread_parser_real_like_fixture():
    t = parse_thread_page((FIX / "real_like" / "thread_page.html").read_text(encoding="utf-8"), BASE + "Thread-Synthetic-7", NOW)
    assert (t.source_post_id, t.tid, t.prefix, t.title) == ("t-7", "7", "DATABASE", "Synthetic thread 7")
    assert t.author == "synth7" and t.posted_at == "2026-10-14 02:12:00"
    assert "Records: 1200" in t.body_text and "alice" in t.body_text
    assert t.images == [BASE + "leak_7.png"]
    assert t.links == ["http://example.invalid/dl/file.zip", "http://example.invalid/more"] and t.download_link == "http://example.invalid/dl/file.zip"      # the anchor labelled "download" (D-094)
    assert t.hidden_content_status == "pending"


def test_hidden_content_markers_are_configurable():
    html = (FIX / "real_like" / "thread_page.html").read_text(encoding="utf-8")
    sel = {"hidden_content_css": ["div.hidden_placeholder"]}
    assert parse_thread_page(html, BASE, NOW, sel).hidden_content_status == "not_applicable"
    html2 = html.replace("<div class='post_body", "<div class='hidden_placeholder'></div><div class='post_body", 1)
    assert parse_thread_page(html2, BASE, NOW, sel).hidden_content_status == "pending"


def test_mock_renderers_match_saved_fixtures():
    assert render_list(1, 116) == (FIX / "real_like" / "list_page.html").read_text(encoding="utf-8")
    assert render_thread(7) == (FIX / "real_like" / "thread_page.html").read_text(encoding="utf-8")


REAL = FIX / "real_html"


@pytest.mark.skipif(not (REAL / "list_page.html").exists(), reason="real sanitised fixtures not present (untracked)")
def test_parsers_on_the_real_sanitised_pages():
    page = parse_list_page((REAL / "list_page.html").read_text(encoding="utf-8"), "https://darkforums.as/Forum-Databases", NOW)
    assert len(page.threads) == 20 and not page.errors and page.total_pages and page.current_page == 1
    assert all(t.source_post_id.startswith("t-") and t.url for t in page.threads)
    for name in ("thread_leak_unlock.html", "thread_before_reply.html"):
        if (REAL / name).exists():
            t = parse_thread_page((REAL / name).read_text(encoding="utf-8"), "https://darkforums.as/Thread-x", NOW)
            assert t.source_post_id.startswith("t-") and t.body_text and t.author


# ---- storage / dedup ------------------------------------------------------------------------------
@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def sample_thread(**kw):
    t = parse_thread_page((FIX / "real_like" / "thread_page.html").read_text(encoding="utf-8"), BASE + "Thread-Synthetic-7", NOW)
    for k, v in kw.items():
        setattr(t, k, v)
    return t


def test_store_twice_creates_no_duplicate_and_raw_stays_untouched(conn):
    site = dedup.ensure_site(conn)
    first = dedup.store_thread(conn, site, sample_thread())
    second = dedup.store_thread(conn, site, sample_thread(title="CHANGED", body_text="CHANGED"))
    assert (first.status, second.status) == ("new", "duplicate")
    assert conn.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 1
    assert conn.execute("SELECT title_raw FROM raw_leaks").fetchone()[0] == "Synthetic thread 7"  # raw never rewritten
    row = conn.execute("SELECT hidden_content_status, images_json FROM leaks").fetchone()
    assert row["hidden_content_status"] == "pending" and json.loads(row["images_json"]) == [BASE + "leak_7.png"]


def test_links_are_recorded_as_text_rows_for_the_agent_never_fetched(conn, monkeypatch):
    import core.fetch as fetch_module
    monkeypatch.setattr(fetch_module, "fetch_page", lambda *a, **k: (_ for _ in ()).throw(AssertionError("link fetched")))
    site = dedup.ensure_site(conn)
    result = dedup.store_thread(conn, site, sample_thread(links=["http://abcdefghijklmnop.onion/x", "https://example.invalid/f"]))
    urls = [r["url"] for r in conn.execute("SELECT url FROM leak_links")]
    assert sorted(urls) == ["http://abcdefghijklmnop.onion/x", "https://example.invalid/f"] and result.link_errors == 0
    assert conn.execute("SELECT DISTINCT found_in FROM leak_links").fetchone()[0] == "visible"


def test_same_content_under_another_post_id_is_flagged(conn):
    site = dedup.ensure_site(conn)
    dedup.store_thread(conn, site, sample_thread())
    twin = dedup.store_thread(conn, site, sample_thread(source_post_id="t-99", tid="99"))
    assert twin.status == "new" and twin.content_duplicate_of == 1


def test_one_bad_link_does_not_stop_the_thread(conn):
    site = dedup.ensure_site(conn)
    result = dedup.store_thread(conn, site, sample_thread(links=["   ", "https://example.invalid/ok"]))
    assert result.status == "new" and result.link_errors == 1
    assert conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0] == 1


# ---- end to end against the mock (read-only, safety chain) ----------------------------------------
def test_scrape_mock_end_to_end_is_read_only_and_idempotent(site, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=site)
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True})
    listing = scrape_list_page(mock.base_url + "/Forum-Databases?page=2", session_path=path, data_dir=site)
    assert len(listing.threads) == 20 and listing.current_page == 2 and listing.total_pages == 3
    main = db.connect(tmp_path / "m.db") if db.init_db(tmp_path / "m.db") is None else None
    site_id = dedup.ensure_site(main, base_url=mock.base_url)
    for row in listing.threads[:3]:
        data = scrape_thread(row.url, session_path=path, data_dir=site)
        data.views, data.replies = row.views, row.replies
        assert dedup.store_thread(main, site_id, data).status == "new"
    again = scrape_thread(listing.threads[0].url, session_path=path, data_dir=site)
    assert dedup.store_thread(main, site_id, again).status == "duplicate"
    assert main.execute("SELECT COUNT(*) FROM raw_leaks").fetchone()[0] == 3
    log = requests.get(mock.base_url + "/__mock/state").json()["log"]
    assert not [e for e in log if e[0] != "GET"]  # read-only: no POST while scraping
    assert not [e for e in log if ".png" in e[1]]  # images are recorded, never fetched


def test_strict_twelve_hour_clock():
    assert parse_forum_datetime("14-10-26, 13:00 PM", NOW) is None
    assert parse_forum_datetime("14-10-26, 00:30 AM", NOW) is None


def test_duplicate_path_retries_links_after_a_crash(conn):
    site = dedup.ensure_site(conn)
    dedup.store_thread(conn, site, sample_thread(links=[]))   # leak stored, links lost
    again = dedup.store_thread(conn, site, sample_thread(links=["https://example.invalid/f"]))
    assert again.status == "duplicate" and conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0] == 1


# ---- audit of D-094 second pass (P3-H1, P3-M1, P3-L1)
@pytest.mark.parametrize("href", ["http://[", "//[::1", "http://a[b]c/", "http://[::1", "https://[bad"])
def test_a_hostile_href_never_crashes_the_thread_parser(href):
    page = (FIX / "real_like" / "thread_page.html").read_text(encoding="utf-8")
    page = page.replace("</body>", f'<div class="post_body"><a href="{href}">download</a> <img src="{href}"></div></body>', 1).replace('href="http://example.invalid/more"', f'href="{href}"')
    t = parse_thread_page(page, BASE + "Thread-Synthetic-9", NOW)             # must not raise ValueError
    assert t is not None


def test_a_word_inside_another_word_is_not_a_download_label():
    from core.urltext import pick_download_link
    assert pick_download_link(["http://shop.example/a"], "text", {"http://shop.example/a": "Middle East Bank"}) is None
    assert pick_download_link(["http://shop.example/a"], "text", {"http://shop.example/a": "Download here"}) == "http://shop.example/a"


def test_find_urls_and_pick_download_link_are_bounded_on_a_hostile_post():
    import time
    from core.urltext import find_urls, pick_download_link
    text = " ".join(f"http://h{i}.example/p" for i in range(20000))
    start = time.time()
    find_urls(text)
    pick_download_link(find_urls(text), text)
    assert time.time() - start < 5
