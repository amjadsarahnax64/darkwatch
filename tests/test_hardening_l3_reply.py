"""Hardening L3 (mutation testing): reply gating, reply filter and wordings pins. FakeSender only: nothing is sent anywhere."""
import random
from datetime import datetime, timedelta, timezone

import pytest

from adapters.darkforums import reply
from core import block_detector, config, fetch, rate_limiter, reply_filter, reply_variants, site_guard
from core.request_budget import BudgetExhausted
from core.site_guard import RealSiteRefused
from core.watchlist import MatchResult
from tests.test_reply import MOCK, OWNER_WORDINGS, FakeSender, conn, queued_leak, row  # noqa: F401  (conn is a fixture)

FORUM = "forum.example"


# ---------------------------------------------------------------- send_reply preconditions ------------------------------------------
@pytest.mark.parametrize("status", ["pending", "revealed", "failed", "not_applicable", "skipped_low_interest"])
def test_only_a_queued_leak_is_ever_replied_to(conn, status):
    # RP01
    lid = queued_leak(conn, status=status)
    sender = FakeSender()
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert (result.sent, result.status, result.reason) == (False, "refused", "leak is not queued")
    assert sender.fetches == 0 and not sender.texts and row(conn, lid)["hidden_content_status"] == status


def test_a_leak_without_a_thread_url_is_refused_with_its_own_reason(conn):
    # RP04
    lid = queued_leak(conn, url=None)
    sender = FakeSender()
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert result.status == "refused" and "no thread URL" in result.reason and sender.fetches == 0


def test_structure_known_needs_both_the_placeholder_and_the_revealed_selector():
    # RP06, RP07
    assert reply.structure_known({"hidden_content_css": ["a"], "revealed_content_css": ["b"]}) is True
    assert reply.structure_known({"hidden_content_css": ["a"], "revealed_content_css": []}) is False
    assert reply.structure_known({"hidden_content_css": [], "revealed_content_css": ["b"]}) is False
    assert reply.structure_known({}) is False


def test_the_reply_kill_switch_stops_a_mock_reply_before_any_request(conn, tmp_path, monkeypatch):
    # RP12 (+CF06/CF12): the flag file named in config.KILL_SWITCH_FILES is what counts
    flag = tmp_path / "cfg" / "KILL_REPLY.flag"
    flag.parent.mkdir()
    flag.write_text("x")
    monkeypatch.setitem(config.KILL_SWITCH_FILES, "reply", flag)
    lid = queued_leak(conn)
    sender = FakeSender()
    result = reply.send_reply(conn, lid, sender=sender, sel=MOCK)
    assert result.status == "refused" and "KILL_REPLY.flag" in result.reason and sender.fetches == 0 and not sender.texts
    assert config.is_killed("reply") is True and config.reply_allowed() is False
    monkeypatch.setattr(config, "ENABLE_AUTO_REPLY", True)
    assert config.reply_allowed() is False  # switch ON but killed
    flag.unlink()
    assert config.is_killed("reply") is False and config.reply_allowed() is True


def test_a_block_flag_in_the_data_dir_stops_the_reply_before_any_request(conn, tmp_path):
    # RP13
    (tmp_path / "BLOCKED.flag").write_text("x")
    lid = queued_leak(conn)
    sender = FakeSender()
    with pytest.raises(block_detector.BlockedError):
        reply.send_reply(conn, lid, sender=sender, sel=MOCK, data_dir=tmp_path)
    assert sender.fetches == 0 and not sender.texts


class RaisingSender(FakeSender):
    def __init__(self, exc, on="post"):
        super().__init__()
        self.exc, self.on = exc, on

    def fetch(self, url):
        if self.on == "reveal" and self.posted:
            raise self.exc
        return super().fetch(url)

    def post_reply(self, url, page_html, text):
        if self.on == "post":
            raise self.exc
        super().post_reply(url, page_html, text)


@pytest.mark.parametrize("exc", [RealSiteRefused("host"), BudgetExhausted("hour", 5), block_detector.BlockedError("captcha")])
def test_fatal_errors_while_posting_propagate_and_are_not_recorded_as_a_failed_reply(conn, exc):
    # RP17, RP18, RP19
    lid = queued_leak(conn)
    with pytest.raises(type(exc)):
        reply.send_reply(conn, lid, sender=RaisingSender(exc), sel=MOCK)
    assert row(conn, lid)["hidden_content_status"] == "queued"  # untouched: not 'failed'
    assert conn.execute("SELECT COUNT(*) FROM site_interactions").fetchone()[0] == 0


def test_a_budget_stop_while_reading_the_revealed_page_is_flagged_and_propagates(conn):
    # RP33: the reply is out; only the read hit the budget. Never reply again, tell the owner.
    lid = queued_leak(conn)
    with pytest.raises(BudgetExhausted):
        reply.send_reply(conn, lid, sender=RaisingSender(BudgetExhausted("hour", 5), on="reveal"), sel=MOCK)
    r = row(conn, lid)
    assert r["hidden_content_status"] == "failed" and r["needs_manual_attention"] == 1 and "read budget" in r["reply_note"]
    assert conn.execute("SELECT status FROM site_interactions").fetchall()[0][0] == "success"


def test_the_reply_takes_its_rate_limiter_turn_before_posting(conn, monkeypatch):
    # RP36
    order = []
    monkeypatch.setattr(rate_limiter, "wait_turn", lambda kind, *a, **k: order.append(("turn", kind)))

    class S(FakeSender):
        def post_reply(self, url, page_html, text):
            order.append(("post", text))
            super().post_reply(url, page_html, text)
    reply.send_reply(conn, queued_leak(conn), sender=S(), sel=MOCK)
    assert [o[0] for o in order] == ["turn", "post"] and order[0][1] == "reply"


def test_only_wordings_used_on_the_same_thread_are_excluded(conn, monkeypatch):
    # RP38: another thread's wordings must not restrict this thread's choice
    lid = queued_leak(conn, ext="t-5")
    other = queued_leak(conn, ext="t-6", url="http://127.0.0.1:%d/Thread-Synthetic-6" % config.MOCK_PORT)
    site = conn.execute("SELECT site_id FROM leaks WHERE id = ?", (lid,)).fetchone()[0]
    for lead, thread, variant in ((other, "t-6", OWNER_WORDINGS[1]), (other, "t-6", OWNER_WORDINGS[2]), (lid, "t-5", OWNER_WORDINGS[0])):
        conn.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) "
                     "VALUES (?, ?, ?, 'reply', ?, '2020-01-01 00:00:00', 'failed')", (site, lead, thread, variant))
    conn.commit()
    seen = []
    real_choose = reply_variants.choose
    monkeypatch.setattr(reply_variants, "choose", lambda used, rng=random: seen.append(list(used)) or real_choose(used, rng))
    reply.send_reply(conn, lid, sender=FakeSender(), sel=MOCK, now=datetime(2030, 1, 1, tzinfo=timezone.utc))
    assert seen == [[OWNER_WORDINGS[0]]]


# ---------------------------------------------------------------- caps ------------------------------------------------------------------
def _attempts(conn, leak, when, n):
    site = conn.execute("SELECT site_id FROM leaks WHERE id = ?", (leak,)).fetchone()[0]
    for i in range(n):
        conn.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) "
                     "VALUES (?, ?, ?, 'reply', 'x', ?, 'success')", (site, leak, f"x-{when}-{i}", when.strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()


def test_first_hour_ramp_applies_only_within_the_first_hour_of_the_very_first_reply(conn):
    # RP24
    now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    lid = queued_leak(conn)
    _attempts(conn, lid, now - timedelta(minutes=30), config.REPLY_FIRST_HOUR_MAX)
    assert "first-hour ramp" in (reply.check_caps(conn, now) or "")  # 10 within the first hour: stop
    conn.execute("DELETE FROM site_interactions")
    _attempts(conn, lid, now - timedelta(hours=2), 1)  # first reply was 2 hours ago: the ramp is over
    _attempts(conn, lid, now - timedelta(minutes=30), config.REPLY_FIRST_HOUR_MAX)
    assert reply.check_caps(conn, now) is None  # 10 in the last hour is fine now (limit 20)
    _attempts(conn, lid, now - timedelta(minutes=20), config.REPLY_MAX_PER_HOUR - config.REPLY_FIRST_HOUR_MAX)
    assert "hourly cap" in (reply.check_caps(conn, now) or "")


def test_pause_comes_after_exactly_the_drawn_number_of_replies(conn):
    # RP31
    from core import checkpoints
    checkpoints.set(conn, "reply_pause_after", 3)
    checkpoints.set(conn, "reply_since_pause", 0)
    sleeps = []
    rng = random.Random(1)
    for _ in range(2):
        reply._pause_if_due(conn, sleeps.append, rng)
    assert sleeps == []  # not yet: 2 of 3
    reply._pause_if_due(conn, sleeps.append, rng)
    assert len(sleeps) == 1 and config.REPLY_PAUSE_SECONDS[0] <= sleeps[0] <= config.REPLY_PAUSE_SECONDS[1]
    assert int(checkpoints.get(conn, "reply_since_pause")) == 0


def test_the_queue_runner_stops_at_the_kill_switch(conn, tmp_path, monkeypatch):
    # RP28
    for i in range(3):
        queued_leak(conn, ext=f"t-{i + 10}", url="http://127.0.0.1:%d/Thread-Synthetic-%d" % (config.MOCK_PORT, i + 10))
    flag = tmp_path / "KILL_REPLY.flag"
    flag.write_text("x")
    monkeypatch.setitem(config.KILL_SWITCH_FILES, "reply", flag)
    sender = FakeSender()
    summary = reply.run_reply_queue(conn, sender, sel=MOCK, sleep=lambda s: None)
    assert summary["stopped"] == "kill_switch" and summary["refused"] == 0 and not sender.texts


def test_the_form_action_may_not_point_to_another_host_even_if_that_host_is_allowed_by_the_guard(monkeypatch):
    # RP27: forum host in the URL, loopback in the form action: the guard alone would allow both hosts; the reply layer refuses
    def boom(*a, **k):
        raise AssertionError("fetch_page must not be reached")
    monkeypatch.setattr(fetch, "fetch_page", boom)
    sender = reply.HttpReplySender(None, sel={"reply_form_css": "form#r", "reply_message_field": "message"})
    page = "<form id='r' action='http://127.0.0.1:%d/steal'><input type='hidden' name='k' value='v'></form>" % config.MOCK_PORT
    with pytest.raises(RealSiteRefused, match="another host"):
        sender.post_reply(f"https://{FORUM}/Thread-1", page, "Thanks for sharing.")


# ---------------------------------------------------------------- reply filter / wordings -------------------------------------------------
def test_a_watchlist_hint_alone_queues_the_leak_leniently():
    # RF08
    d = reply_filter.decide(MatchResult(hints=["Some Company"]), "not_applicable", "low")
    assert (d.status, d.layer) == (reply_filter.QUEUED, "b_lenient")
    assert reply_filter.decide(MatchResult(), "not_applicable", "low").status == reply_filter.ARCHIVED


def test_approval_needs_the_matching_hash_not_just_the_owner_flag(tmp_path):
    # RV02
    path = tmp_path / "v.yaml"
    text = config.REPLY_VARIANTS_FILE.read_text(encoding="utf-8")
    import re
    text = re.sub(r"approved_by_owner:.*", "approved_by_owner: true", text)
    path.write_text(re.sub(r"approved_sha256:.*", 'approved_sha256: "deadbeef"', text), encoding="utf-8")
    assert reply_variants.is_approved(path) is False
    path.write_text(re.sub(r"approved_sha256:.*", f'approved_sha256: "{reply_variants.wordings_hash(OWNER_WORDINGS)}"', text), encoding="utf-8")
    assert reply_variants.is_approved(path) is True


def test_is_approved_never_raises_for_a_missing_or_broken_file(tmp_path):
    # RV07
    assert reply_variants.is_approved(tmp_path / "missing.yaml") is False
    bad = tmp_path / "bad.yaml"
    bad.write_text("variants: [unclosed\n  - : :")
    assert reply_variants.is_approved(bad) is False


def test_choose_still_answers_when_all_four_wordings_were_used():
    # RV06
    assert reply_variants.choose(OWNER_WORDINGS, random.Random(1)) in OWNER_WORDINGS
