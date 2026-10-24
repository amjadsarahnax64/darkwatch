"""D-094: the dashboard review batch - A link extractor, B download link, C non-leak categories out of the reply queue, D model health from every outcome, E monitor page state,
F personal-data masking. Synthetic data only."""
import csv
import json
import sqlite3
import time

import pytest

from core import categories, db, dedup, leak_analyzer, llm_client, model_health, model_ledger, pii_mask, site_guard, urltext
from tests.test_phase8 import FakeLLM, answer


# ------------------------------------------------------------------ A: where a URL ends
@pytest.mark.parametrize("text,expected", [
    ("https://voney.in/mobile/images/birthday_wish/birthday_wish.jpg,,,2018-09-27", ["https://voney.in/mobile/images/birthday_wish/birthday_wish.jpg"]),
    ("see https://a.example/x, and https://b.example/y; then (https://c.example/z).", ["https://a.example/x", "https://b.example/y", "https://c.example/z"]),
    ('"https://q.example/a" \'https://r.example/b\' <https://s.example/c>', ["https://q.example/a", "https://r.example/b", "https://s.example/c"]),
    ("https://t.example/file.rar?x=1&y=2.", ["https://t.example/file.rar?x=1&y=2"]),
    ("https://u.example/p\nhttps://v.example/q\thttps://w.example/r", ["https://u.example/p", "https://v.example/q", "https://w.example/r"]),
    ("no url here, just a comma", []),
])
def test_urls_end_at_comma_whitespace_and_quotes(text, expected):
    assert urltext.find_urls(text) == expected


def test_the_scraper_uses_the_new_extractor_and_old_stored_links_are_cleaned_for_display():
    from adapters.darkforums import thread_scraper
    html = ("<div class='post classic'><div class='post_body'>rows: https://voney.in/m/images/birthday_wish.jpg,,,2018-09-27 and a.b@x.com:pw</div></div>")
    from bs4 import BeautifulSoup
    body = BeautifulSoup(html, "html.parser").select_one(".post_body")
    assert thread_scraper._external_links(body, "https://forum.example.invalid/Thread-1") == ["https://voney.in/m/images/birthday_wish.jpg"]
    assert urltext.clean_for_display("https://voney.in/x.jpg,,,2018-09-27") == "https://voney.in/x.jpg" and urltext.clean_for_display("https://a.b/c;x") == "https://a.b/c"


# ------------------------------------------------------------------ B: which link is "the download"
def test_download_link_prefers_a_file_host_or_a_cue_and_is_otherwise_empty():
    victim = "https://kiassure.com"
    assert urltext.pick_download_link([victim], f"Database of {victim} 128k rows") is None                    # leak 1: the victim's own site is not a download
    assert urltext.pick_download_link(["https://adobeconsultant.co.uk"], "target: https://adobeconsultant.co.uk") is None       # leak 4
    assert urltext.pick_download_link([victim, "https://mega.nz/file/abc"], "x") == "https://mega.nz/file/abc"                  # a known file host wins, wherever it is
    assert urltext.pick_download_link(["https://x.example/a", "https://y.example/b"], "Download: https://y.example/b") == "https://y.example/b"      # a cue right before it
    far = "Download " + "words of a long unrelated sentence " * 4 + "https://x.example/a"
    assert urltext.pick_download_link(["https://x.example/a"], far) is None                                                  # the cue is too far before the link
    assert urltext.pick_download_link([], "") is None and urltext.pick_download_link(None, None) is None
    assert urltext.pick_download_link(["https://sub.gofile.io/d/1"], "") == "https://sub.gofile.io/d/1"


# ------------------------------------------------------------------ C: non-leak categories never enter the reply queue
@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "r.db"
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def add(conn, ext, title, body="a visible post text that is long enough to be analysed by the model " * 2):
    return conn.execute("INSERT INTO leaks (site_id, external_id, title, description, origin, published_at) VALUES (?,?,?,?,?,?)",
                        (dedup.ensure_site(conn), ext, title, body, "live", "2026-01-01 00:00:00")).lastrowid


def status(conn, lid):
    return tuple(conn.execute("SELECT hidden_content_status, reply_layer FROM leaks WHERE id = ?", (lid,)).fetchone())


@pytest.mark.parametrize("category", ["service_advertisement", "Service Advertisement", "service-advertisement", "advertisement of a hacking service"])
def test_a_non_leak_category_is_never_queued_even_for_a_palestinian_or_interesting_post(conn, category):
    lid = add(conn, "n" + category[:5], "Ramallah shop.ps 0day tool for sale")
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.95, interest="high", category=category, severity_score=1)]))
    assert status(conn, lid) == ("skipped_low_interest", "archive")


def test_a_real_leak_category_is_still_queued_by_the_usual_rules(conn):
    lid = add(conn, "l1", "Ramallah customers shop.ps")
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.95, interest="high", category="data leak")]))
    assert status(conn, lid)[0] == "queued"
    assert not categories.is_non_leak("data leak") and categories.is_non_leak("service_advertisement")


def test_the_queue_tool_takes_already_queued_non_leaks_out_and_touches_nothing_else(conn, tmp_path, capsys):
    from tools import reevaluate_queue
    ad, leak, revealed = add(conn, "a", "ad"), add(conn, "b", "leak"), add(conn, "c", "revealed ad")
    for lid, cat in ((ad, "service_advertisement"), (leak, "data_leak"), (revealed, "service_advertisement")):
        conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, geo_classification, analyzed_at) VALUES (?, 'preliminary', ?, 'not_applicable', '2026-01-01')", (lid, cat))
    conn.execute("UPDATE leaks SET hidden_content_status='queued', reply_layer='d_partial' WHERE id IN (?, ?)", (ad, leak))
    conn.execute("UPDATE leaks SET hidden_content_status='revealed' WHERE id = ?", (revealed,))
    conn.commit()
    path = str(tmp_path / "r.db")
    assert reevaluate_queue.main(["--db", path]) == 0 and f"leak {ad}" in capsys.readouterr().out and status(conn, ad)[0] == "queued"      # dry run
    assert reevaluate_queue.main(["--db", path, "--apply"]) == 0
    assert status(conn, ad) == ("skipped_low_interest", "archive") and status(conn, leak)[0] == "queued" and status(conn, revealed)[0] == "revealed"
    reevaluate_queue.main(["--db", path, "--apply"])
    assert status(conn, ad) == ("skipped_low_interest", "archive")


# ------------------------------------------------------------------ D: model health records every failure kind
def test_an_empty_reply_is_recorded_and_three_in_a_row_sideline_the_model_briefly(tmp_path):
    health = model_health.ModelHealth(tmp_path / "h.db")
    for _ in range(2):
        health.record_failure("m", "empty", "empty_reply")
    assert health.is_available("m")
    health.record_failure("m", "empty", "empty_reply")
    assert not health.is_available("m")
    health.record_success("m")
    assert health.is_available("m")


def test_call_llm_records_an_empty_reply_in_model_health(tmp_path):
    health = model_health.ModelHealth(tmp_path / "h.db")
    ALLOWED = "nvidia/nemotron-3-super-120b-a12b"

    def empty(*a, **k):
        raise llm_client.EmptyReply("empty content")
    with pytest.raises(llm_client.LLMContentError):
        llm_client.call_llm(ALLOWED, [{"role": "user", "content": "x"}], chain=[ALLOWED], transport=empty, health=health, sleep=lambda s: None)
    row = sqlite3.connect(tmp_path / "h.db").execute("SELECT consecutive_failures, last_error FROM model_health WHERE model = ?", (ALLOWED,)).fetchone()
    assert row[0] == 1 and row[1].startswith("empty_reply")


def test_the_probe_records_every_outcome_in_model_health(tmp_path, monkeypatch):
    from tools import text_model_probe
    import requests

    def transport(base, model, messages, max_tokens, timeout):
        if "lightning" in model:
            raise llm_client.EmptyReply("empty content")
        if "gpt-oss" in model:
            raise requests.ReadTimeout("slow")
        if "super" in model:
            resp = requests.Response()
            resp.status_code = 429
            raise requests.HTTPError("429", response=resp)
        return "pong", model
    monkeypatch.setattr(llm_client, "_http_transport", transport)
    assert text_model_probe.main(["--health-db", str(tmp_path / "h.db")]) == 0
    got = {r[0]: r[1:] for r in sqlite3.connect(tmp_path / "h.db").execute("SELECT model, status, consecutive_failures, last_error FROM model_health")}
    assert got["nvidia/nemotron-3.5-lightning-30b-a3b"][1:] == (1, "empty_reply")
    assert got["openai/gpt-oss-20b"][1] == 1 and got["nvidia/nemotron-3-super-120b-a12b"][0] == "unhealthy"
    assert got["nvidia/nemotron-3-ultra-550b-a55b"] == ("healthy", 0, None)


def test_the_ledger_last_outcome_per_model_is_available_for_the_dashboard(tmp_path, monkeypatch):
    monkeypatch.setattr(model_ledger, "REAL_PORTS", (8080,))
    monkeypatch.setenv("DARKWATCH_SESSION_ID", "d")
    a = model_ledger.begin(8080, "t", "m1", tmp_path)
    model_ledger.end(a, 8080, "m1", 200, 1.0, tmp_path, "empty_reply")
    b = model_ledger.begin(8080, "t", "m2", tmp_path)
    model_ledger.end(b, 8080, None, "timeout", 90.0, tmp_path, "timeout")
    model_ledger.begin(8080, "t", "m3", tmp_path)                       # a call that never got a result
    last = model_ledger.last_outcomes(tmp_path)
    assert last["m1"]["outcome"] == "empty_reply" and last["m2"]["outcome"] == "timeout" and last["m3"]["outcome"] == "no result"


# ------------------------------------------------------------------ E: the monitor page after a session
def test_the_scheduler_records_a_cycle_that_ends_the_monitor_on_purpose(tmp_path):
    import random
    from core import checkpoints, live_monitor, scheduler
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)

    def cycle(guard):
        raise live_monitor.MonitorDone("session complete: 5 leaks stored")
    clock = [1_000_000.0]
    mon = scheduler.Monitor(tmp_path, conn, cycle, clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s), notify=lambda m: None, rng=random.Random(1), interval=1800, first_delay_max=0)
    assert mon.run().startswith("finished: session complete")
    assert checkpoints.get(conn, "monitor_cycles") == "1" and "session complete" in checkpoints.get(conn, "monitor_last_result") and checkpoints.get(conn, "monitor_last_cycle_at")


def test_the_monitor_page_and_the_status_command_show_the_session_and_drop_the_stale_label(tmp_path, capsys):
    from dashboard.app import create_app
    from tools import run_monitor
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO sites (id, name) VALUES (1, 's')")
        conn.execute("INSERT INTO scrape_runs (site_id, mode, started_at, finished_at, leaks_found, leaks_new, status) VALUES (1, 'live', '2026-10-24 10:55:00', '2026-10-24 10:58:00', 17, 10, 'completed')")
    for i in range(3):
        site_guard.ledger_append(tmp_path, {"event": "request", "id": f"r{i}", "historical": False, "host": "h", "ts": "2026-10-24T10:55:00Z", "resource_type": "document" if i == 0 else "script", "phase": "session:s1"})
    site_guard.write_signed_flag(tmp_path, site_guard.SESSION_GATE_FLAG, {"session_id": "s1"})
    site_guard.close_session(tmp_path, "finished: session complete: 10 leaks stored", "s1", {"leaks": 10, "documents": 12})
    page = create_app(db_path=str(path), data_dir=str(tmp_path)).test_client().get("/monitor").get_data(as_text=True)
    assert "must be 0" not in page and "Last supervised session" in page and "session complete: 10 leaks stored" in page
    assert "Recent scrape runs" in page and "completed" in page and "17" in page
    assert run_monitor.main(["--status", "--db", str(path), "--data-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "must be 0" not in out and "last supervised session: s1" in out and "ledger lines since then" in out


# ------------------------------------------------------------------ F: personal-data masking
SAMPLE = ("ali.hassan@gmail.com:Passw0rd123 | phone +970 599 123 456 | 0599123456 | card 4111 1111 1111 1111 | IBAN DE89 3704 0044 0532 0130 00 | password: hunter22 | "
          "md5 5f4dcc3b5aa765d61d8327deb882cf99 | date 2018-09-27 12:30:00 | v1.2.3.4 | id 123456 | https://example.org/path:thing")


def test_masking_hides_personal_data_and_keeps_everything_else():
    m = pii_mask.mask(SAMPLE)
    for secret in ("ali.hassan", "gmail", "Passw0rd123", "599 123 456", "0599123456", "4111 1111 1111", "DE89 3704", "hunter22", "5f4dcc3b5aa765d61d8327deb882cf99"):
        assert secret not in m, (secret, m)
    for kept in ("2018-09-27 12:30:00", "v1.2.3.4", "id 123456", "https://example.org/path:thing", "a***@g***.com", "**** **** **** 1111"):
        assert kept in m, (kept, m)
    assert pii_mask.mask(m) == m                                   # idempotent
    assert pii_mask.mask(None) is None and pii_mask.mask("") == "" and pii_mask.mask(5) == 5


def test_a_long_number_that_is_not_a_card_is_masked_as_a_number_not_as_a_card():
    out = pii_mask.mask("ref 1234 5678 9012 3456")                              # fails the Luhn check
    assert "1234 5678" not in out and "****" not in out


def test_default_on_and_the_two_ways_to_see_raw(monkeypatch):
    assert pii_mask.enabled() and not pii_mask.enabled(raw_requested=True)
    monkeypatch.setenv("DARKWATCH_MASK_PII", "0")
    assert not pii_mask.enabled()


def test_the_dashboard_masks_by_default_and_shows_raw_only_with_the_query(conn, tmp_path):
    from dashboard.app import create_app
    lid = add(conn, "pii", "Dump of bob@example.com", "row: bob@example.com:Secret123 phone +970 599 000 111")
    conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, geo_classification, summary, evidence, analyzed_at, model_used) VALUES (?, 'preliminary', 'data_leak', 'not_applicable', 'rows like bob@example.com', 'bob@example.com:Secret123', '2026-01-01', 'm')", (lid,))
    conn.commit()
    client = create_app(db_path=str(tmp_path / "r.db"), data_dir=str(tmp_path)).test_client()
    masked = client.get(f"/leaks/{lid}").get_data(as_text=True)
    for page in (masked, client.get("/leaks").get_data(as_text=True)):
        assert "bob@example.com" not in page and "Secret123" not in page and "599 000 111" not in page
    assert "b***@e***.com" in masked and "masked on this page" in masked
    raw = client.get(f"/leaks/{lid}?raw=1").get_data(as_text=True)
    assert "bob@example.com" in raw and "RAW view" in raw


def test_the_export_is_masked_unless_raw_is_asked_for(conn, tmp_path, capsys):
    from tools import export_leaks
    add(conn, "x1", "Dump of bob@example.com", "row bob@example.com:Secret123")
    conn.commit()
    out = tmp_path / "e.csv"
    assert export_leaks.main(["--db", str(tmp_path / "r.db"), "--out", str(out)]) == 0
    text = out.read_text()
    assert "bob@example.com" not in text and "b***@e***.com" in text and "masked" in capsys.readouterr().out
    raw = tmp_path / "raw.csv"
    export_leaks.main(["--db", str(tmp_path / "r.db"), "--out", str(raw), "--raw"])
    assert "bob@example.com" in raw.read_text() and oct(raw.stat().st_mode & 0o777) == "0o600"
    assert list(csv.DictReader(open(out)))[0]["external_id"] == "x1"


def test_the_raw_text_stays_in_the_database_untouched(conn):
    lid = add(conn, "keep", "t", "bob@example.com:Secret123")
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.02)]))
    assert conn.execute("SELECT description FROM leaks WHERE id = ?", (lid,)).fetchone()[0] == "bob@example.com:Secret123"


# ---- audit of D-094 (H1, M1, M2, M3, L5)
@pytest.mark.parametrize("hostile", ["http://[", "see http://[::1 x", "http://[::1", "https://[abc", "x http://[ y https://ok.example/a"])
def test_hostile_bracket_urls_never_crash_the_extractor(hostile):
    out = urltext.find_urls(hostile)
    assert isinstance(out, list) and ("https://ok.example/a" in out or "ok.example" not in hostile)
    assert urltext.pick_download_link(["http://[", "https://[::1"], hostile) is None


@pytest.mark.parametrize("url", ["https://evil.com\\@mega.nz/", "https://mega.nz@evil.com/", "https://mega.nz.evil.example/", "https://evil.com/?mega.nz", "https://user:pw@mega.nz/f"])
def test_spoofed_hosts_are_never_chosen_as_the_download(url):
    assert urltext.pick_download_link([url], "an unrelated sentence about nothing") is None          # (a link right after a cue word is a different rule)
    if "\\" in url or "@" in url.split("//", 1)[-1].split("/", 1)[0]:
        assert urltext.pick_download_link([url], f"Download: {url}") is None                       # backslash / userinfo: never chosen, cue or not


@pytest.mark.parametrize("raw", ["data_leak_advertising_platform", "advertising_data", "promo_codes_leak", "leaked_tutorial_accounts", "selling_access_to_database", "email_promo_database"])
def test_leak_categories_that_mention_advertising_are_still_leaks(raw):
    assert categories.normalize(raw) != "service_advertisement" and not categories.is_non_leak(raw)


@pytest.mark.parametrize("raw", ["service_advertisement", "advertisement", "hacking_service_offer", "promo", "tutorial"])
def test_plain_advertisements_stay_non_leaks(raw):
    assert categories.is_non_leak(raw)


def test_the_partial_rule_tool_never_queues_back_an_archived_non_leak(conn, tmp_path, capsys):
    from tools import reevaluate_hidden
    NOTICE = "Hidden Content\nYou must reply to this thread to view this content or\nupgrade your account.\nNote: Upgrade your account to see all hidden content on every post without replying."
    lid = add(conn, "ad", "hacking service for sale", NOTICE)
    conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, geo_classification, countries, model_used, analyzed_at) VALUES (?, 'preliminary', 'service_advertisement', 'not_applicable', '[\"global\"]', 'm', '2026-01-01')", (lid,))
    conn.execute("UPDATE leaks SET hidden_content_status='skipped_low_interest', reply_layer='archive' WHERE id = ?", (lid,))
    conn.commit()
    assert reevaluate_hidden.main(["--db", str(tmp_path / "r.db"), "--apply-partial-rule", "--apply"]) == 0
    assert status(conn, lid) == ("skipped_low_interest", "archive")


def test_the_export_is_created_0600_even_with_a_permissive_umask(conn, tmp_path):
    import os
    from tools import export_leaks
    add(conn, "u1", "t")
    conn.commit()
    old = os.umask(0)
    try:
        export_leaks.main(["--db", str(tmp_path / "r.db"), "--out", str(tmp_path / "e.csv")])
    finally:
        os.umask(old)
    assert oct((tmp_path / "e.csv").stat().st_mode & 0o777) == "0o600"


def test_an_anchor_labelled_download_wins_over_a_later_plain_link():
    links = ["http://example.invalid/dl/file.zip", "http://example.invalid/more"]
    assert urltext.pick_download_link(links, "download see http://example.invalid/more", {links[0]: "download"}) == links[0]
    assert urltext.pick_download_link(links, "see http://example.invalid/more", {links[0]: "click here"}) is None


# ---- D-098: empty replies count per DISTINCT item
def test_the_same_item_answering_empty_again_adds_no_strike(tmp_path):
    health = model_health.ModelHealth(tmp_path / "h.db")
    for _ in range(6):
        health.record_failure("m", "empty", "empty_reply", item_key="aaaa1111")
    assert health.is_available("m")
    row = sqlite3.connect(tmp_path / "h.db").execute("SELECT consecutive_failures, last_error FROM model_health WHERE model='m'").fetchone()
    assert row == (1, "empty_reply:aaaa1111")


def test_three_distinct_items_answering_empty_sideline_the_model_and_a_success_resets(tmp_path):
    health = model_health.ModelHealth(tmp_path / "h.db")
    for key in ("k1", "k2", "k1", "k3"):
        health.record_failure("m", "empty", "empty_reply", item_key=key)
    assert not health.is_available("m")
    health.record_success("m")
    assert health.is_available("m")
    health.record_failure("m", "empty", "empty_reply", item_key="k1")                    # after a success the old keys are forgotten
    assert sqlite3.connect(tmp_path / "h.db").execute("SELECT consecutive_failures FROM model_health WHERE model='m'").fetchone()[0] == 1


def test_a_different_failure_kind_in_between_resets_the_distinct_set(tmp_path):
    health = model_health.ModelHealth(tmp_path / "h.db")
    health.record_failure("m", "empty", "empty_reply", item_key="k1")
    health.record_failure("m", "timeout", "ReadTimeout")
    health.record_failure("m", "empty", "empty_reply", item_key="k1")
    assert sqlite3.connect(tmp_path / "h.db").execute("SELECT consecutive_failures FROM model_health WHERE model='m'").fetchone()[0] == 3


def test_call_llm_counts_a_poison_prompt_once_however_often_it_is_retried(tmp_path):
    health = model_health.ModelHealth(tmp_path / "h.db")
    ALLOWED = "nvidia/nemotron-3-super-120b-a12b"

    def empty(*a, **k):
        raise llm_client.EmptyReply("empty content")
    for _ in range(5):                                                                     # the same leak, every cycle
        with pytest.raises(llm_client.LLMContentError):
            llm_client.call_llm(ALLOWED, [{"role": "user", "content": "the poison post"}], chain=[ALLOWED], transport=empty, health=health, sleep=lambda s: None)
    assert health.is_available(ALLOWED)
    for text in ("post a", "post b"):                                                      # two more DIFFERENT posts: poison + a + b = 3 distinct items
        with pytest.raises(llm_client.LLMContentError):
            llm_client.call_llm(ALLOWED, [{"role": "user", "content": text}], chain=[ALLOWED], transport=empty, health=health, sleep=lambda s: None)
    assert not health.is_available(ALLOWED)                                                # poison, a and b = 3 distinct items = 3 strikes
