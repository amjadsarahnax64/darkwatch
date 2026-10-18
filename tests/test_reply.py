import json
import random
from datetime import datetime, timedelta, timezone

import pytest
import requests

from adapters.darkforums import auth, reply, selectors
from adapters.darkforums.thread_scraper import scrape_thread
from core import block_detector, config, db, dedup, fetch, rate_limiter, reply_variants
from core import site_guard
from core.site_guard import RealSiteRefused

OWNER_WORDINGS = ("Thanks for sharing.", "Appreciate the share, thanks.", "Nice post, thank you.", "Thanks for the info.")
MOCK = selectors.MOCK_REPLY_STRUCTURE
REAL_URL = "https://darkforums.example/Thread-x"
LOCKED, OPEN = "<div class='hidden-lock'>locked</div>", "<div class='hidden-content'>secret part <a href='http://example.invalid/h.zip'>mirror</a> <img src='/h.png'></div>"


@pytest.fixture
def unapproved(tmp_path):
    path = tmp_path / "unapproved.yaml"
    text = config.REPLY_VARIANTS_FILE.read_text(encoding="utf-8")
    import re
    text = re.sub(r"approved_by_owner:.*", "approved_by_owner: false", text)
    text = re.sub(r"approved_sha256:.*", 'approved_sha256: ""', text)
    path.write_text(text, encoding="utf-8")
    return path


class FakeSender:
    def __init__(self, reveal=True, fail_post=False, raise_block=False, placeholder=True):
        self.posted, self.texts, self.fetches = False, [], 0
        self.reveal, self.fail_post, self.raise_block, self.placeholder = reveal, fail_post, raise_block, placeholder

    def fetch(self, url):
        self.fetches += 1
        if self.posted and self.reveal:
            return OPEN
        return LOCKED if self.placeholder else "<p>nothing hidden</p>"

    def post_reply(self, url, page_html, text, thread_id=None):
        if self.raise_block:
            raise block_detector.BlockedError("captcha")
        if self.fail_post:
            raise ConnectionError("down")
        self.posted = True
        self.texts.append(text)


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "r.db"
    db.init_db(path)
    c = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield c
    c.close()
    rate_limiter.configure(None)


def queued_leak(conn, ext="t-5", url="http://127.0.0.1:8765/Thread-Synthetic-5", status="queued", origin="live"):
    site = dedup.ensure_site(conn)
    conn.execute("INSERT OR IGNORE INTO raw_leaks (source_post_id, title_raw, body_text_raw) VALUES (?, 'raw title', 'raw body')", (ext,))
    lid = conn.execute("INSERT INTO leaks (site_id, external_id, title, description, raw_url, hidden_content_status, origin, images_json) "
                       "VALUES (?,?,?,?,?,?,?,'[]')", (site, ext, "raw title", "raw body", url, status, origin)).lastrowid
    conn.commit()
    return lid


def row(conn, lid):
    return conn.execute("SELECT * FROM leaks WHERE id = ?", (lid,)).fetchone()


# ---------------------------------------------------------------- wordings (decision 7) ----------------------------
def test_the_four_owner_wordings_exact_and_the_owner_approval_is_valid():
    variants, data = reply_variants.load()
    assert variants == OWNER_WORDINGS == reply_variants.APPROVED_WORDINGS
    assert data["approved_by_owner"] is True and reply_variants.is_approved() is True  # owner approved them (decision 7)


def test_unapproved_copy_is_not_approved(unapproved):
    assert reply_variants.load(unapproved)[1]["approved_by_owner"] is False and reply_variants.is_approved(unapproved) is False


def test_approval_is_bound_to_the_exact_words(tmp_path):
    path = tmp_path / "v.yaml"
    path.write_text(config.REPLY_VARIANTS_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    text = path.read_text(encoding="utf-8").replace("approved_by_owner: false", "approved_by_owner: true").replace(
        'approved_sha256: ""', f'approved_sha256: "{reply_variants.wordings_hash(OWNER_WORDINGS)}"')
    path.write_text(text, encoding="utf-8")
    assert reply_variants.is_approved(path)
    path.write_text(text.replace("Nice post, thank you.", "Great post, cheers."), encoding="utf-8")
    assert not reply_variants.is_approved(path)  # an edited wording cancels the approval (and is refused as altered)
    with pytest.raises(reply_variants.VariantsError):
        reply_variants.load(path)


def test_choice_is_random_and_never_reuses_a_wording_on_a_thread():
    seen = {reply_variants.choose([], random.Random(i)) for i in range(60)}
    assert seen == set(OWNER_WORDINGS)
    for i in range(30):
        assert reply_variants.choose(OWNER_WORDINGS[:3], random.Random(i)) == OWNER_WORDINGS[3]


# ---------------------------------------------------------------- fail closed ---------------------------------------
def test_unknown_hidden_content_structure_never_replies_and_asks_for_attention(conn):
    lid = queued_leak(conn)
    sender = FakeSender()
    empty = {"hidden_content_css": [], "revealed_content_css": []}  # exactly the real config today (D-027)
    for _ in range(3):
        result = reply.send_reply(conn, lid, sender=sender, sel=empty)
        assert (result.sent, result.status) == (False, "refused") and "structure unknown" in result.reason
    assert sender.fetches == 0 and not sender.texts  # not even a page was requested
    assert row(conn, lid)["needs_manual_attention"] == 1 and row(conn, lid)["hidden_content_status"] == "queued"
    alerts = conn.execute("SELECT alert_type, severity FROM alerts").fetchall()
    assert len(alerts) == 1 and tuple(alerts[0]) == ("script_stopped", "normal")  # one dashboard alert, no flood, no Discord
    assert conn.execute("SELECT COUNT(*) FROM site_interactions").fetchone()[0] == 0


def test_the_real_selectors_file_is_empty_so_the_real_site_is_always_refused():
    sel = selectors.load()
    assert sel["hidden_content_css"] == [] and sel["revealed_content_css"] == [] and not reply.structure_known(sel)


def test_real_host_needs_gate_switch_and_owner_approved_wordings(conn, tmp_path, monkeypatch, unapproved):
    lid = queued_leak(conn, url=REAL_URL)
    sender = FakeSender()
    real_sel = {"hidden_content_css": ["div.hidden-lock"], "revealed_content_css": ["div.hidden-content"]}
    data_dir = tmp_path / "d"
    data_dir.mkdir()
    monkeypatch.setattr("core.site_guard.real_host", lambda: "darkforums.example")  # the configured forum host (L6-07)
    approved = tmp_path / "approved.yaml"
    approved.write_text(config.REPLY_VARIANTS_FILE.read_text(encoding="utf-8").replace("approved_by_owner: false", "approved_by_owner: true").replace(
        'approved_sha256: ""', f'approved_sha256: "{reply_variants.wordings_hash(OWNER_WORDINGS)}"'), encoding="utf-8")

    def attempt(**kw):
        return reply.send_reply(conn, lid, sender=sender, real_sel=real_sel, data_dir=data_dir, variants_path=kw.get("variants", unapproved))
    assert "gate closed" in attempt().reason                    # 1. no PILOT_GATE_OPEN.flag
    site_guard.write_signed_flag(data_dir, "PILOT_GATE_OPEN.flag")
    assert "switch off" in attempt().reason                     # 2. gate open but the auto-reply switch is off
    monkeypatch.setattr(config, "ENABLE_AUTO_REPLY", True)
    assert "not approved" in attempt().reason                   # 3. wordings not approved by the owner
    assert not sender.texts
    result = attempt(variants=approved)                         # 4. everything in place (fake sender: no network)
    assert (result.sent, result.status) == (True, "revealed") and result.variant in OWNER_WORDINGS
    (data_dir / "PILOT_DONE.flag").write_text("x")              # the gate closes again after the pilot
    lid2 = queued_leak(conn, ext="t-6", url=REAL_URL + "2")
    assert "gate closed" in reply.send_reply(conn, lid2, sender=sender, real_sel=real_sel, data_dir=data_dir, variants_path=approved).reason


# ---------------------------------------------------------------- the reply itself (mock-shaped) --------------------
def test_reply_reveals_and_stores_hidden_content_without_touching_scraped_raw_columns(conn):
    lid = queued_leak(conn)
    sender = FakeSender()
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert (result.sent, result.status) == (True, "revealed") and sender.texts == [result.variant] and result.variant in OWNER_WORDINGS
    leak = row(conn, lid)
    assert leak["hidden_content_status"] == "revealed" and "secret part" in leak["description"] and leak["needs_manual_attention"] == 0
    raw = conn.execute("SELECT * FROM raw_leaks WHERE source_post_id = 't-5'").fetchone()
    assert (raw["title_raw"], raw["body_text_raw"]) == ("raw title", "raw body")  # scraped columns untouched
    assert raw["reply_status"] == "succeeded" and "secret part" in raw["hidden_body_text_raw"]
    assert json.loads(raw["hidden_links_raw"])["links"] == ["http://example.invalid/h.zip"]
    links = conn.execute("SELECT url, found_in FROM leak_links").fetchall()
    assert [tuple(r) for r in links] == [("http://example.invalid/h.zip", "hidden")]
    interaction = conn.execute("SELECT thread_id, action_type, reply_variant, status FROM site_interactions").fetchall()
    assert [tuple(r) for r in interaction] == [("t-5", "reply", result.variant, "success")]


def test_never_a_second_reply_on_the_same_thread(conn):
    lid = queued_leak(conn)
    sender = FakeSender()
    assert reply.send_reply(conn, lid, sender=sender, sel=MOCK).sent
    conn.execute("UPDATE leaks SET hidden_content_status = 'queued' WHERE id = ?", (lid,))  # even if someone re-queues it
    conn.commit()
    second = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert not second.sent and "never twice" in second.reason and len(sender.texts) == 1
    assert conn.execute("SELECT COUNT(*) FROM site_interactions").fetchone()[0] == 1


def test_no_placeholder_means_no_reply(conn):
    lid = queued_leak(conn)
    sender = FakeSender(placeholder=False)
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert (result.sent, result.status) == (False, "no_hidden_content") and not sender.texts
    assert row(conn, lid)["hidden_content_status"] == "not_applicable"


def test_reveal_not_recognised_is_a_failure_for_the_owner_but_still_never_repeated(conn):
    lid = queued_leak(conn)
    sender = FakeSender(reveal=False)  # a wrong / unknown "revealed" selector must not look like success
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert result.sent and result.status == "failed"
    assert row(conn, lid)["hidden_content_status"] == "failed" and row(conn, lid)["needs_manual_attention"] == 1
    assert conn.execute("SELECT status FROM site_interactions").fetchone()[0] == "success"  # the reply is out: never twice
    assert conn.execute("SELECT reply_status FROM raw_leaks").fetchone()[0] == "failed"


def test_a_failed_post_is_recorded_and_does_not_stop_the_queue(conn):
    bad, good = queued_leak(conn, ext="t-5"), queued_leak(conn, ext="t-10", url="http://127.0.0.1:8765/Thread-Synthetic-10")
    senders = {"t-5": FakeSender(fail_post=True), "t-10": FakeSender()}

    class Router:
        def fetch(self, url):
            return senders["t-5" if url.endswith("-5") else "t-10"].fetch(url)

        def post_reply(self, url, html, text):
            return senders["t-5" if url.endswith("-5") else "t-10"].post_reply(url, html, text)
    summary = reply.run_reply_queue(conn, Router(), sel=MOCK, sleep=lambda s: None)
    assert summary["failed"] == 1 and summary["revealed"] == 1
    assert row(conn, bad)["hidden_content_status"] == "failed" and row(conn, good)["hidden_content_status"] == "revealed"
    assert [r[0] for r in conn.execute("SELECT status FROM site_interactions ORDER BY id")] == ["failed", "success"]


def test_a_block_propagates_and_stops_the_whole_queue(conn):
    queued_leak(conn, ext="t-5")
    queued_leak(conn, ext="t-10", url="http://127.0.0.1:8765/Thread-Synthetic-10")
    sender = FakeSender(raise_block=True)
    with pytest.raises(block_detector.BlockedError):
        reply.run_reply_queue(conn, sender, sel=MOCK, sleep=lambda s: None)
    assert conn.execute("SELECT COUNT(*) FROM site_interactions WHERE status = 'success'").fetchone()[0] == 0


# ---------------------------------------------------------------- pacing (decision 18) -------------------------------
def add_success(conn, count, minutes_ago, start=0):
    when = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")
    site = dedup.ensure_site(conn)
    for i in range(count):
        conn.execute("INSERT INTO site_interactions (site_id, thread_id, action_type, reply_variant, performed_at, status) VALUES (?,?,?,?,?,?)",
                     (site, f"old-{minutes_ago}-{start + i}", "reply", OWNER_WORDINGS[0], when, "success"))
    conn.commit()


def test_pacing_constants_are_the_owner_defaults():
    assert (config.REPLY_MAX_PER_HOUR, config.REPLY_MAX_PER_DAY, config.REPLY_FIRST_HOUR_MAX) == (20, 120, 10)
    assert config.REPLY_PAUSE_EVERY == (8, 12) and config.REPLY_PAUSE_SECONDS == (60, 180)


def test_first_hour_ramp_hourly_and_daily_caps(conn):
    assert reply.check_caps(conn) is None
    add_success(conn, 10, 5)  # ten replies within the first hour of the very first reply
    assert "first-hour ramp" in reply.check_caps(conn)
    conn.execute("DELETE FROM site_interactions")
    add_success(conn, 19, 90, start=0)   # started 90 minutes ago: past the ramp
    add_success(conn, 19, 10)             # 19 in the last hour
    assert reply.check_caps(conn) is None
    add_success(conn, 1, 3, start=100)
    assert "hourly cap" in reply.check_caps(conn)
    conn.execute("DELETE FROM site_interactions")
    add_success(conn, 60, 90 * 6, start=0)
    add_success(conn, 60, 60 * 5, start=100)
    assert "daily cap" in reply.check_caps(conn)


def test_a_cap_defers_without_sending_and_the_queue_runner_stops_cleanly(conn):
    add_success(conn, 10, 5)
    lid = queued_leak(conn)
    sender = FakeSender()
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert (result.sent, result.status) == (False, "deferred") and not sender.fetches
    assert row(conn, lid)["hidden_content_status"] == "queued"  # stays queued for later, not failed
    assert reply.run_reply_queue(conn, sender, sel=MOCK, sleep=lambda s: None)["stopped"].startswith("cap:")


def test_random_pause_after_8_to_12_replies(conn):
    slept = []
    for i in range(30):
        lid = queued_leak(conn, ext=f"t-{i}", url=f"http://127.0.0.1:8765/Thread-Synthetic-{i}")
    # no caps in this test: pretend the ramp is over
    conn.execute("INSERT INTO site_interactions (site_id, thread_id, action_type, performed_at, status) VALUES (1,'ancient','reply',?, 'success')",
                 ((datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),))
    conn.commit()

    class Always(FakeSender):
        def fetch(self, url):
            return OPEN if url in self.done else LOCKED

        def __init__(self):
            super().__init__()
            self.done = set()

        def post_reply(self, url, html, text):
            self.done.add(url)
    summary = reply.run_reply_queue(conn, Always(), sel=MOCK, sleep=slept.append, rng=random.Random(7), max_replies=19)
    assert summary["revealed"] == 19 and 1 <= len(slept) <= 2  # below the hourly cap of 20
    assert all(60 <= s <= 180 for s in slept)


# ---------------------------------------------------------------- end to end on the mock server --------------------
def test_end_to_end_on_the_mock_one_reply_reveals_hidden_content(site, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=site)
    main = db.connect(tmp_path / "m.db") if db.init_db(tmp_path / "m.db") is None else None
    site_id = dedup.ensure_site(main, base_url=mock.base_url)
    thread = scrape_thread(mock.base_url + "/Thread-Synthetic-5", session_path=path, data_dir=site)
    assert dedup.store_thread(main, site_id, thread).status == "new"
    main.execute("UPDATE leaks SET hidden_content_status = 'queued' WHERE external_id = 't-5'")
    main.commit()
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True})
    with fetch.BrowserSession(path) as session:
        sender = reply.HttpReplySender(session, sel=MOCK, data_dir=site)
        leak_id = main.execute("SELECT id FROM leaks").fetchone()[0]
        first = reply.send_reply(main, leak_id, sender=sender, sel=MOCK, data_dir=site)
        again = reply.send_reply(main, leak_id, sender=sender, sel=MOCK, data_dir=site)
    state = requests.get(mock.base_url + "/__mock/state").json()
    assert (first.sent, first.status, first.reason) == (True, "revealed", "") and not again.sent
    assert len(state["replies"]) == 1 and state["replies"][0][0] == "5" and state["replies"][0][1] in OWNER_WORDINGS  # exactly one POST
    assert [e for e in state["log"] if e[0] == "POST"] == [["POST", "/newreply.php?tid=5&processed=1"]]
    assert main.execute("SELECT hidden_content_status FROM leaks").fetchone()[0] == "revealed"
    assert "credentials sample" in main.execute("SELECT hidden_body_text_raw FROM raw_leaks").fetchone()[0]
    hidden = [tuple(r) for r in main.execute("SELECT url, found_in FROM leak_links WHERE found_in = 'hidden'")]
    assert hidden and not [e for e in state["log"] if "example.invalid" in e[1] or ".png" in e[1]]  # hidden links/images never fetched


def test_a_403_on_the_reply_post_stops_everything(site, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=site)
    main = db.connect(tmp_path / "m2.db") if db.init_db(tmp_path / "m2.db") is None else None
    site_id = dedup.ensure_site(main, base_url=mock.base_url)
    for tid in ("5", "10"):
        dedup.store_thread(main, site_id, scrape_thread(mock.base_url + f"/Thread-Synthetic-{tid}", session_path=path, data_dir=site))
    main.execute("UPDATE leaks SET hidden_content_status = 'queued'")
    main.commit()
    sent = []
    monitor = block_detector.BlockMonitor(data_dir=site, notify=sent.append, detector=block_detector.BlockDetector(status_streak_limit=0))
    with fetch.BrowserSession(path) as session:
        sender = reply.HttpReplySender(session, sel=MOCK, data_dir=site, monitor=monitor)
        original = sender.post_reply

        def block_on_post(url, html, text):
            requests.post(mock.base_url + "/__mock/control", json={"mode": "403"})
            return original(url, html, text)
        sender.post_reply = block_on_post
        with pytest.raises(block_detector.BlockedError):
            reply.run_reply_queue(main, sender, sel=MOCK, data_dir=site, sleep=lambda s: None)
    assert (site / "BLOCKED.flag").exists() and len(sent) == 1
    assert main.execute("SELECT COUNT(*) FROM site_interactions WHERE status = 'success'").fetchone()[0] == 0


def test_tool_needs_start_and_refuses_a_real_host(tmp_path):
    from tools import run_replies
    assert run_replies.main([]) == 0
    assert run_replies.main(["--start", "--base-url", "https://darkforums.example", "--data-dir", str(tmp_path)]) == 2  # guard: no gate


# ---------------------------------------------------------------- audit follow-ups (D-036) ---------------------------
def test_the_mock_structure_can_never_unlock_a_real_host(conn, tmp_path, monkeypatch):
    lid = queued_leak(conn, url=REAL_URL)
    data_dir = tmp_path / "d"
    data_dir.mkdir()
    site_guard.write_signed_flag(data_dir, "PILOT_GATE_OPEN.flag")
    monkeypatch.setattr(config, "ENABLE_AUTO_REPLY", True)
    approved = tmp_path / "approved.yaml"
    approved.write_text(config.REPLY_VARIANTS_FILE.read_text(encoding="utf-8").replace("approved_by_owner: false", "approved_by_owner: true").replace(
        'approved_sha256: ""', f'approved_sha256: "{reply_variants.wordings_hash(OWNER_WORDINGS)}"'), encoding="utf-8")
    sender = FakeSender()
    # gate open, switch on, wordings approved, the CALLER hands over the mock pair: still refused (real selectors are empty)
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK, data_dir=data_dir, variants_path=approved)
    assert (result.sent, result.status) == (False, "refused") and "structure unknown" in result.reason and not sender.texts


def test_crash_between_post_and_record_never_causes_a_second_post(conn, monkeypatch):
    lid = queued_leak(conn)
    sender = FakeSender()
    monkeypatch.setattr(reply, "_record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    with pytest.raises(RuntimeError):
        reply.send_reply(conn, lid, sender=sender, sel=MOCK)  # the POST went out, the result was lost
    monkeypatch.undo()
    again = reply.send_reply(conn, lid, sender=sender, sel=MOCK)  # a restart finds the claim
    assert (again.sent, again.status) == (False, "refused") and "may have been sent" in again.reason
    assert len(sender.texts) == 1 and row(conn, lid)["needs_manual_attention"] == 1


def test_two_runners_on_one_leak_post_only_once(tmp_path):
    import threading
    path = tmp_path / "race.db"
    db.init_db(path)
    setup = db.connect(path)
    lid = queued_leak(setup)
    setup.close()
    barrier = threading.Barrier(2)

    class Slow(FakeSender):
        def fetch(self, url):
            if not self.posted:
                try:
                    barrier.wait(timeout=5)  # both runners pass the placeholder check before either claims
                except threading.BrokenBarrierError:
                    pass
            return super().fetch(url)
    shared, results = Slow(), []
    rate_limiter.configure(tmp_path, scale=0.0)

    def runner():
        c = db.connect(path)
        try:
            results.append(reply.send_reply(c, lid, sender=shared, sel=MOCK))
        except Exception as exc:  # noqa: BLE001
            results.append(exc)
        finally:
            c.close()
    threads = [threading.Thread(target=runner) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(shared.texts) == 1  # exactly one POST
    check = db.connect(path)
    assert check.execute("SELECT COUNT(*) FROM site_interactions WHERE status = 'success'").fetchone()[0] <= 1
    rate_limiter.configure(None)


def test_reply_form_cannot_redirect_the_post_to_another_host():
    class Session:
        context = None
    sender = reply.HttpReplySender(Session(), sel=MOCK)
    page = "<form action='http://evil.example/newreply.php?tid=1' method='post'><input type='hidden' name='my_post_key' value='x'></form>"
    with pytest.raises(RealSiteRefused):
        sender.post_reply("http://127.0.0.1:8765/Thread-Synthetic-5", page, "Thanks for sharing.")


def test_http_error_on_the_post_is_a_failure_and_counts_toward_the_caps(site, mock, tmp_path):
    path = str(tmp_path / "s.json")
    auth.login(path, data_dir=site)
    main = db.connect(tmp_path / "m3.db") if db.init_db(tmp_path / "m3.db") is None else None
    site_id = dedup.ensure_site(main, base_url=mock.base_url)
    dedup.store_thread(main, site_id, scrape_thread(mock.base_url + "/Thread-Synthetic-5", session_path=path, data_dir=site))
    main.execute("UPDATE leaks SET hidden_content_status = 'queued'")
    main.commit()
    with fetch.BrowserSession(path) as session:
        sender = reply.HttpReplySender(session, sel=MOCK, data_dir=site)
        original = sender.post_reply
        sender.post_reply = lambda url, html, text: original(url, html.replace("tok-abc123", "wrong-key"), text)  # the mock answers 400
        result = reply.send_reply(main, 1, sender=sender, sel=MOCK, data_dir=site)
    assert (result.sent, result.status) == (False, "failed")
    assert main.execute("SELECT status FROM site_interactions").fetchone()[0] == "failed"
    assert len(reply._attempts(main, real_host=False)) == 1  # a failed attempt counts toward the caps


def test_mock_replies_do_not_start_the_real_sites_ramp(conn):
    site = dedup.ensure_site(conn)
    mock_leak = queued_leak(conn, ext="m-1", url="http://127.0.0.1:8765/Thread-Synthetic-1", status="revealed")
    for i in range(10):
        conn.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, performed_at, status) VALUES (?,?,?,?,?,?)",
                     (site, mock_leak, f"m-{i}", "reply", "2020-01-01 00:00:00", "success"))
    conn.commit()
    assert reply.check_caps(conn, real_host=True) is None  # ten old MOCK replies do not count for the real host
    assert reply.check_caps(conn, real_host=False) is None  # and they are long past the windows anyway


def test_approval_needs_a_real_boolean_true(tmp_path, unapproved):
    path = tmp_path / "v.yaml"
    text = unapproved.read_text(encoding="utf-8").replace('approved_sha256: ""', f'approved_sha256: "{reply_variants.wordings_hash(OWNER_WORDINGS)}"')
    for value in ('"false"', '"yes"', "1"):
        path.write_text(text.replace("approved_by_owner: false", f"approved_by_owner: {value}"), encoding="utf-8")
        assert not reply_variants.is_approved(path), value
    path.write_text(text.replace("approved_by_owner: false", "approved_by_owner: true"), encoding="utf-8")
    assert reply_variants.is_approved(path)


def test_hidden_content_storage_is_size_capped(conn):
    lid = queued_leak(conn)

    class Huge(FakeSender):
        def fetch(self, url):
            if self.posted:
                return "<div class='hidden-content'>" + ("x" * 200000) + "".join(f"<a href='http://example.invalid/{i}'>l</a>" for i in range(300)) + "</div>"
            return LOCKED
    reply.send_reply(conn, lid, sender=Huge(), sel=MOCK)
    raw = conn.execute("SELECT hidden_body_text_raw, hidden_links_raw FROM raw_leaks").fetchone()
    assert len(raw[0]) <= reply.MAX_HIDDEN_CHARS and len(json.loads(raw[1])["links"]) <= reply.MAX_HIDDEN_LINKS
