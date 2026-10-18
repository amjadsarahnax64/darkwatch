"""Step 8: reply preflight (P9-A), no POST replay on 307 (L6-08), exact reply form (L6-09/L2-09), atomic cap (L6-10), stop after 3 failures (L5-03)."""
import sqlite3
import threading

import pytest

from adapters.darkforums import reply
from core import config, db, fetch, rate_limiter, site_guard
from tests.test_reply import FakeSender, MOCK, queued_leak
from tools import preflight_reply

FORM = "<form action='{action}' method='post'>{hidden}<textarea name='message'></textarea></form>"
THREAD = "http://127.0.0.1:8765/Thread-Synthetic-5"


def sender():
    class S:
        pass
    return reply.HttpReplySender(S(), sel=MOCK | {"reply_form_css": "form", "reply_message_field": "message"})


@pytest.fixture
def posted(monkeypatch):
    calls = []
    monkeypatch.setattr(fetch, "fetch_page", lambda url, **k: calls.append((url, k["data"])) or type("R", (), {"status": 200})())
    return calls


def post(action, hidden="<input type='hidden' name='my_post_key' value='k'><input type='hidden' name='tid' value='5'>", thread_id="t-5", url=THREAD):
    sender().post_reply(url, FORM.format(action=action, hidden=hidden), "Thanks for sharing.", thread_id=thread_id)


def test_L6_09_the_exact_newreply_form_is_used_and_only_needed_hidden_fields_are_sent(posted):
    post("/newreply.php?tid=5&processed=1", hidden="<input type='hidden' name='my_post_key' value='k'><input type='hidden' name='tid' value='5'>"
                                                 "<input type='hidden' name='evil' value='x'><input type='hidden' name='action' value='do_newreply'>")
    url, data = posted[0]
    assert url == "http://127.0.0.1:8765/newreply.php?tid=5&processed=1"
    assert set(data) == {"my_post_key", "tid", "action", "message"}


@pytest.mark.parametrize("action", ["/usercp.php?action=do_profile&x=newreply.php&tid=5", "/member.php?evil=newreply.php", "/newreply.php?tid=5&evil=1",
                                    "/newreply.php?tid=999", "/sub/newreply.php.php", "/newreply.php;x=1"])
def test_L6_09_forms_with_a_wrong_path_query_or_thread_are_refused(posted, action):
    with pytest.raises(ValueError):
        post(action)
    assert not posted


def test_L6_09_other_host_or_scheme_are_guard_refusals_and_a_bad_action_value_is_refused(posted):
    with pytest.raises(site_guard.RealSiteRefused):
        post("http://evil.example/newreply.php?tid=5")
    with pytest.raises(site_guard.RealSiteRefused):
        post("https://127.0.0.1:8765/newreply.php?tid=5")
    with pytest.raises(ValueError):
        post("/newreply.php?tid=5", hidden="<input type='hidden' name='action' value='do_profile'>")
    with pytest.raises(ValueError):
        post("/newreply.php?tid=5", hidden="<input type='hidden' name='tid' value='6'>")
    assert not posted


def test_L6_09_two_valid_forms_are_ambiguous_and_refused(posted):
    page = FORM.format(action="/newreply.php?tid=5", hidden="") * 2
    with pytest.raises(ValueError):
        sender().post_reply(THREAD, page, "x", thread_id="t-5")
    assert not posted


def test_L6_08_a_307_on_a_post_is_never_replayed_and_a_302_still_becomes_a_get(monkeypatch, tmp_path):
    seen = []

    class Resp:
        def __init__(self, status, loc=None):
            self.status, self.headers = status, ({"location": loc} if loc else {})
        def body(self): return b"ok"

    class Req:
        def post(self, url, form=None, max_redirects=0, headers=None):
            seen.append(("POST", url))
            return Resp(307, "/again")
        def get(self, url, max_redirects=0, headers=None):
            seen.append(("GET", url))
            return Resp(200)
    session = type("S", (), {"context": type("C", (), {"request": Req()})()})()
    with pytest.raises(fetch.UnsafeRedirect):
        fetch._post_with_hops(session, "http://127.0.0.1:%d/p" % config.MOCK_PORT, {"a": "b"}, tmp_path, False, False)
    assert seen == [("POST", "http://127.0.0.1:%d/p" % config.MOCK_PORT)]  # exactly one POST
    Req.post = lambda self, url, form=None, max_redirects=0, headers=None: (seen.append(("POST", url)), Resp(302, "/done"))[1]
    seen.clear()
    status, final, _, hops = fetch._post_with_hops(session, "http://127.0.0.1:%d/p" % config.MOCK_PORT, {"a": "b"}, tmp_path, False, False)
    assert status == 200 and [m for m, _ in seen] == ["POST", "GET"]


def test_L6_08_a_failed_reply_after_an_unsafe_redirect_keeps_its_claim_and_is_not_repeated(tmp_path, monkeypatch):
    path = tmp_path / "r.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    try:
        lid = queued_leak(conn)

        class Redirecting(FakeSender):
            n = 0
            def post_reply(self, url, page_html, text, thread_id=None):
                Redirecting.n += 1
                raise fetch.UnsafeRedirect("POST answered HTTP 307: not replayed")
        s = Redirecting()
        r = reply.send_reply(conn, lid, sender=s, sel=MOCK)
        assert not r.sent and r.status == "failed"
        again = reply.send_reply(conn, lid, sender=s, sel=MOCK)
        assert Redirecting.n == 1 and not again.sent  # one POST only, ever
    finally:
        conn.close()
        rate_limiter.configure(None)


def test_L6_10_concurrent_runners_cannot_exceed_the_first_hour_cap(tmp_path):
    path = tmp_path / "race.db"
    db.init_db(path)
    setup = db.connect(path)
    leaks = [queued_leak(setup, ext=f"t-{n}", url=f"http://127.0.0.1:8765/Thread-Synthetic-{n}") for n in (101, 102, 103, 104)]
    for i in range(config.REPLY_FIRST_HOUR_MAX - 1):
        setup.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) "
                      "VALUES (1, NULL, ?, 'reply', 'x', datetime('now'), 'failed')", (f"old{i}",))
    setup.commit()
    setup.close()
    rate_limiter.configure(tmp_path, scale=0.0)
    barrier, sent, errors = threading.Barrier(len(leaks)), [], []

    def runner(lid):
        try:
            c = db.connect(path)
            barrier.wait()
            r = reply.send_reply(c, lid, sender=FakeSender(), sel=MOCK, now=None)
            sent.append(r.sent)
            c.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))
    threads = [threading.Thread(target=runner, args=(lid,)) for lid in leaks]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        rate_limiter.configure(None)
    assert not errors, errors
    assert sum(sent) == 1  # 9 of 10 slots were used: exactly one more reply in total, never two


def test_L6_10_a_claim_without_a_result_counts_against_the_cap(tmp_path):
    path = tmp_path / "c.db"
    db.init_db(path)
    conn = db.connect(path)
    for i in range(config.REPLY_FIRST_HOUR_MAX):
        lid = queued_leak(conn, ext=f"t-{i}", url=f"http://127.0.0.1:8765/Thread-Synthetic-{i}")
        conn.execute("INSERT INTO reply_claims (site_id, thread_id, leak_id, claimed_at) VALUES (1, ?, ?, datetime('now'))", (f"t-{i}", lid))
    conn.commit()
    assert reply.check_caps(conn, real_host=False) is None  # the old count ignores claims in flight
    assert "cap reached" in reply.check_caps(conn, real_host=False, include_in_flight=True)


def test_L5_03_the_queue_stops_after_three_consecutive_failures_and_alerts_once(tmp_path):
    path = tmp_path / "q.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    try:
        for n in range(6):
            queued_leak(conn, ext=f"t-{n}", url=f"http://127.0.0.1:8765/Thread-Synthetic-{n}")
        summary = reply.run_reply_queue(conn, FakeSender(fail_post=True), sel=MOCK, sleep=lambda s: None)
        assert summary["stopped"] == "consecutive_failures" and summary["failed"] == 3
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE severity = 'critical' AND message LIKE 'reply queue stopped%'").fetchone()[0] == 1
        again = reply.run_reply_queue(conn, FakeSender(fail_post=True), sel=MOCK, sleep=lambda s: None)
        assert again["failed"] <= 3
        assert conn.execute("SELECT COUNT(*) FROM alerts WHERE message LIKE 'reply queue stopped%'").fetchone()[0] == 1  # one alert per day
    finally:
        conn.close()
        rate_limiter.configure(None)


def test_L5_03_a_success_resets_the_failure_streak(tmp_path):
    path = tmp_path / "q2.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    try:
        for n in range(5):
            queued_leak(conn, ext=f"t-{n}", url=f"http://127.0.0.1:8765/Thread-Synthetic-{n}")

        class Alternating(FakeSender):
            calls = 0
            def post_reply(self, url, page_html, text, thread_id=None):
                Alternating.calls += 1
                if Alternating.calls % 3 != 0:
                    raise RuntimeError("fail")
                super().post_reply(url, page_html, text)
        summary = reply.run_reply_queue(conn, Alternating(), sel=MOCK, sleep=lambda s: None)
        assert summary["stopped"] != "consecutive_failures"
    finally:
        conn.close()
        rate_limiter.configure(None)


def test_P9_A_preflight_reply_is_green_for_the_owner_defaults_and_red_on_each_violation(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    levels = dict((t, l) for l, t in preflight_reply.run_checks(tmp_path))
    assert "FAIL" not in levels.values()
    assert any(l == "WARN" and "UNKNOWN" in t for t, l in levels.items()) or "OK" in levels.values()
    monkeypatch.setattr(config, "ENABLE_AUTO_REPLY", True)
    assert any(l == "FAIL" and "ENABLE_AUTO_REPLY" in t for l, t in levels_of(tmp_path))
    monkeypatch.setattr(config, "ENABLE_AUTO_REPLY", False)
    monkeypatch.setattr(config, "REPLY_MAX_PER_HOUR", 99)
    assert any(l == "FAIL" and "pacing drift" in t for l, t in levels_of(tmp_path))
    monkeypatch.setattr(config, "REPLY_MAX_PER_HOUR", 20)
    monkeypatch.setattr(site_guard, "real_host", lambda: None)
    assert any(l == "FAIL" and "SITE_REAL_BASE_URL" in t for l, t in levels_of(tmp_path))
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    (tmp_path / "BLOCKED.flag").write_text("x")
    assert any(l == "FAIL" and "stop flag" in t for l, t in levels_of(tmp_path))
    (tmp_path / "BLOCKED.flag").unlink()
    (tmp_path / site_guard.DONE_FLAG).write_text("x")
    assert any(l == "FAIL" and "PILOT_DONE" in t for l, t in levels_of(tmp_path))


def levels_of(tmp_path):
    return preflight_reply.run_checks(tmp_path)


def test_P9_A_unapproved_wordings_and_maybe_sent_claims_are_red(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    monkeypatch.setattr(preflight_reply.reply_variants, "is_approved", lambda *a, **k: False)
    assert any(l == "FAIL" and "wordings" in t for l, t in preflight_reply.run_checks(tmp_path))
    monkeypatch.undo()
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    path = tmp_path / "d.db"
    db.init_db(path)
    conn = db.connect(path)
    lid = queued_leak(conn)
    conn.execute("INSERT INTO reply_claims (site_id, thread_id, leak_id, claimed_at) VALUES (1, 't-5', ?, datetime('now'))", (lid,))
    conn.commit()
    conn.close()
    assert any(l == "FAIL" and "maybe" not in t and "claim" in t for l, t in preflight_reply.run_checks(tmp_path, path))


def test_P9_A_the_gate_tool_uses_the_preflight(monkeypatch, tmp_path):
    from tools import open_pilot_gate
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    monkeypatch.setattr(preflight_reply.reply_variants, "is_approved", lambda *a, **k: False)
    ok, text = open_pilot_gate.check_reply_preflight(tmp_path)
    assert not ok and "wordings" in text


# ---- phase 13 audit follow-ups -------------------------------------------------------------------------------------------------------
def test_audit_H1_login_manual_runs_with_default_arguments(monkeypatch, tmp_path):
    from scripts import login_manual
    monkeypatch.setenv("SESSION_STORAGE_PATH", str(tmp_path / "s.json"))
    with pytest.raises(Exception) as exc:
        login_manual.run(base_url="https://forum.example", headless=True, on_ready=lambda page: None, data_dir=tmp_path)
    assert not isinstance(exc.value, UnboundLocalError)  # refused by the guard (no gate), but the default session path worked


def test_audit_M1_an_empty_or_loose_key_signs_nothing(tmp_path):
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    assert site_guard.gate_open(tmp_path)
    key = tmp_path / site_guard.KEY_NAME
    import os
    os.chmod(key, 0o644)
    assert not site_guard.gate_open(tmp_path)
    os.chmod(key, 0o600)
    key.write_bytes(b"")
    assert not site_guard.gate_open(tmp_path)
    key.write_bytes(b"short")
    assert not site_guard.gate_open(tmp_path)


def test_audit_M8_a_failing_discord_does_not_burn_the_hourly_tokens(tmp_path, monkeypatch):
    from adapters.darkforums.thread_scraper import ThreadData
    from core import dedup, palestine_notify, palestine_pipeline
    path = tmp_path / "n.db"
    db.init_db(path)
    conn = db.connect(path)
    conn.row_factory = sqlite3.Row
    site = dedup.ensure_site(conn)
    for i in range(1, 10):
        dedup.store_thread(conn, site, ThreadData(source_post_id=f"t-{i}", tid=str(i), url=f"http://127.0.0.1:8765/Thread-{i}", title="t", body_text="b"))
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda m: False)  # Discord down
    for i in range(1, 10):
        palestine_pipeline.raise_alert(conn, conn.execute("SELECT * FROM leaks WHERE id = ?", (i,)).fetchone(), 9, data_dir=tmp_path)
    sent = []
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda m: sent.append(m) or True)
    palestine_pipeline.raise_alert(conn, conn.execute("SELECT * FROM leaks WHERE id = 1").fetchone(), 9, data_dir=tmp_path)
    assert len(sent) == 1  # nine failed sends burned nothing: the retry still goes out
    conn.close()


def test_audit_L4_an_unreadable_login_counter_fails_closed(tmp_path, monkeypatch):
    from adapters.darkforums import auth
    monkeypatch.setattr(auth.request_budget, "total_used", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    assert auth.login_failures(tmp_path) >= auth.MAX_LOGIN_ATTEMPTS


def test_audit_M5_a_loop_worker_is_not_blocked_by_output_and_its_group_is_stopped(tmp_path):
    from core import agent_runner
    db.init_db(tmp_path / "darkwatch.db")
    proc = agent_runner.start_loop("link", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, sleep=1)
    assert proc.stdout is None and (tmp_path / "agent_link_worker.log").exists()  # a file, not a pipe
    import time
    time.sleep(2)  # let the worker install its SIGTERM handler
    assert agent_runner.stop_loop(proc, grace=30) == 0


def test_audit_M4_the_dry_run_does_not_take_the_site_lock(monkeypatch, tmp_path):
    from tools import open_pilot_gate
    calls = []

    def runner(cmd, **k):
        calls.append(" ".join(str(c) for c in cmd))
        return type("R", (), {"stdout": "free", "returncode": 0})()
    ok, text = open_pilot_gate.check_site_lock(runner, acquire=False)
    assert ok and not any("acquire" in c for c in calls)
