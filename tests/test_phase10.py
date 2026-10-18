"""Phase 10: FULL pass on revealed leaks + Palestine pipeline. SYNTHETIC leaks and a fake LLM only."""
import json

import pytest

from core import db, dedup, leak_analyzer, palestine_pipeline
from core.llm_client import LLMUnavailableError
from tests.test_phase8 import FakeLLM, WL, add_leak, answer, deep_answer, status_of


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "p10.db"
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def alerts(conn):
    return [tuple(r) for r in conn.execute("SELECT leak_id, alert_type, severity FROM alerts")]


def full_answer(conf, evidence="customers of the shop", israel=False, **kw):
    return answer(conf, israel=israel, interest="high", evidence=evidence, **kw)


# ---------------------------------------------------------------- Palestine pipeline -----------------------------------
def test_palestine_label_triggers_alert_and_deep_analysis_automatically(conn):
    lid = add_leak(conn, "t-1", "Ramallah shop customers", "customers of the shop in ramallah, shop.ps, +970599000111")
    llm = FakeLLM(answer(0.95, interest="high", severity_score=9))
    leak_analyzer.run_preliminary(conn, WL, call=llm)
    assert alerts(conn) == [(lid, "palestine_leak", "critical")]  # severity >= 8 is critical
    deep = conn.execute("SELECT * FROM palestine_deep_analysis").fetchall()
    assert len(deep) == 1 and deep[0]["leak_id"] == lid
    stored = json.loads(deep[0]["affected_entities"])
    assert stored["entities"][0]["name"] == "Example Shop" and stored["evidence"]
    assert len(llm.deep_calls) == 1 and llm.deep_calls[0][2].get("sensitive") is True  # real text: sensitive (D-017)


@pytest.mark.parametrize("conf,israel", [(0.05, True), (0.5, True), (0.1, False)])
def test_israel_only_ambiguous_and_unrelated_end_silently(conn, conf, israel):
    add_leak(conn, "t-2", "x", "some israeli shop customers")
    llm = FakeLLM(answer(conf, israel=israel))
    leak_analyzer.run_preliminary(conn, WL, call=llm)
    assert alerts(conn) == [] and not llm.deep_calls  # no alert, no extra processing, no extra LLM call
    assert conn.execute("SELECT COUNT(*) FROM palestine_deep_analysis").fetchone()[0] == 0


def test_one_alert_per_leak_and_a_later_pass_updates_the_deep_row(conn):
    lid = add_leak(conn, "t-3", "x", "customers of the shop in ramallah")
    llm = FakeLLM([answer(0.9, interest="high"), full_answer(0.95)], deep=lambda m: deep_answer(m, cause_analysis="first"))
    leak_analyzer.run_preliminary(conn, WL, call=llm)
    conn.execute("UPDATE leaks SET hidden_content_status = 'revealed' WHERE id = ?", (lid,))
    conn.commit()
    llm.deep = lambda m: deep_answer(m, cause_analysis="updated after the full pass")
    result = leak_analyzer.run_full(conn, WL, call=llm)
    assert result.analyzed == 1
    assert alerts(conn) == [(lid, "palestine_leak", "normal")]  # still ONE alert
    rows = conn.execute("SELECT cause_analysis FROM palestine_deep_analysis").fetchall()
    assert [r[0] for r in rows] == ["updated after the full pass"]  # updated in place, not a second row


def test_deep_failure_keeps_the_alert_and_the_next_run_fills_the_analysis(conn):
    lid = add_leak(conn, "t-4", "x", "customers of the shop in ramallah")
    llm = FakeLLM(answer(0.9, interest="high"), deep=LLMUnavailableError("allow-listed model down"))
    leak_analyzer.run_preliminary(conn, WL, call=llm)
    assert alerts(conn) == [(lid, "palestine_leak", "normal")]  # the owner is told even without the deep part
    assert conn.execute("SELECT COUNT(*) FROM palestine_deep_analysis").fetchone()[0] == 0
    retry = palestine_pipeline.run_pending(conn, call=FakeLLM([]))
    assert retry["created"] == 1 and conn.execute("SELECT COUNT(*) FROM palestine_deep_analysis").fetchone()[0] == 1
    assert len(alerts(conn)) == 1
    assert palestine_pipeline.run_pending(conn, call=FakeLLM([]))["created"] == 0  # nothing left to do


def test_a_fabricated_deep_evidence_is_rejected(conn):
    add_leak(conn, "t-5", "x", "customers of the shop in ramallah")
    llm = FakeLLM(answer(0.9, interest="high"), deep=lambda m: deep_answer(m, evidence="this quote is not in the post at all"))
    leak_analyzer.run_preliminary(conn, WL, call=llm)
    assert conn.execute("SELECT COUNT(*) FROM palestine_deep_analysis").fetchone()[0] == 0 and len(alerts(conn)) == 1


def test_no_discord_anywhere_in_analysis_code():
    import pathlib
    for name in ("leak_analyzer.py", "palestine_pipeline.py", "geo.py"):
        text = (pathlib.Path(__file__).parent.parent / "core" / name).read_text().lower()
        assert "discord_notify" not in text and "send_alert" not in text  # leak output goes to the dashboard only
    # the single exception (P12-E, step 7): core/palestine_notify.py sends one compact id/score line for CRITICAL Palestine leaks


# ---------------------------------------------------------------- full pass --------------------------------------------
def revealed_leak(conn, ext, body, **kw):
    lid = add_leak(conn, ext, "title " + ext, body, **kw)
    conn.execute("UPDATE leaks SET hidden_content_status = 'revealed' WHERE id = ?", (lid,))
    conn.commit()
    return lid


def test_full_pass_only_on_revealed_leaks_and_adds_a_second_record(conn):
    pending = add_leak(conn, "t-10", "x", "pending leak body text")
    revealed = revealed_leak(conn, "t-11", "customers of the shop plus the revealed credentials part")
    llm = FakeLLM(full_answer(0.1, evidence="customers of the shop"))
    result = leak_analyzer.run_full(conn, WL, call=llm)
    assert result.analyzed == 1 and len(llm.calls) == 1
    passes = [(r["leak_id"], r["pass_type"]) for r in conn.execute("SELECT leak_id, pass_type FROM leak_analysis")]
    assert passes == [(revealed, "full")] and (pending, "full") not in passes
    assert leak_analyzer.run_full(conn, WL, call=FakeLLM(full_answer(0.1))).analyzed == 0  # already has its full record
    assert llm.calls[0][2].get("sensitive") is True


def test_full_pass_evidence_is_mandatory_and_must_be_a_quote(conn):
    for i, bad in enumerate(("", "short", "this sentence does not occur anywhere in the text", None)):
        revealed_leak(conn, f"t-12{i}", "customers of the shop plus the revealed credentials part")
        payload = json.loads(full_answer(0.4))
        payload["evidence"] = bad
        result = leak_analyzer.run_full(conn, WL, call=FakeLLM(json.dumps(payload)))
        assert result.failed and result.analyzed == 0
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis").fetchone()[0] == 0


def test_israel_only_leak_reclassified_palestine_after_the_full_pass_raises_the_alert(conn):
    lid = revealed_leak(conn, "t-13", "customers of the shop in tel aviv, israeli numbers, and the revealed part with +970 contacts")
    leak_analyzer.run_preliminary(conn, WL, call=FakeLLM(answer(0.1, israel=True, interest="low")))
    assert alerts(conn) == [] and palestine_pipeline.latest_geo(conn, lid) == "israel_only"  # silent so far
    llm = FakeLLM(full_answer(0.85, evidence="customers of the shop in tel aviv", israel=True))
    leak_analyzer.run_full(conn, WL, call=llm)
    assert palestine_pipeline.latest_geo(conn, lid) == "palestine"  # reclassified (>= 0.70, even with an Israel signal)
    assert alerts(conn) == [(lid, "palestine_leak", "normal")] and len(llm.deep_calls) == 1
    assert conn.execute("SELECT COUNT(*) FROM urgent_leaks").fetchone()[0] == 1


def test_israel_only_stays_silent_when_the_full_pass_does_not_confirm_palestine(conn):
    lid = revealed_leak(conn, "t-14", "customers of the shop in tel aviv, israeli numbers only")
    leak_analyzer.run_preliminary(conn, WL, call=FakeLLM(answer(0.1, israel=True)))
    llm = FakeLLM(full_answer(0.25, evidence="customers of the shop in tel aviv", israel=True))
    leak_analyzer.run_full(conn, WL, call=llm)
    assert palestine_pipeline.latest_geo(conn, lid) == "israel_only" and alerts(conn) == [] and not llm.deep_calls


def test_full_pass_ambiguous_goes_to_the_silent_log_and_batches_survive_bad_items(conn):
    a = revealed_leak(conn, "t-15", "customers of the shop in tel aviv and jerusalem revealed part")
    b = revealed_leak(conn, "t-16", "customers of the second shop revealed part")
    c = revealed_leak(conn, "t-17", "customers of the third shop revealed part")
    llm = FakeLLM([full_answer(0.5, evidence="customers of the shop in tel aviv", israel=True), "garbage",
                   full_answer(0.1, evidence="customers of the third shop")])
    result = leak_analyzer.run_full(conn, WL, call=llm)
    assert result.analyzed == 2 and [f[0] for f in result.failed] == [b]
    assert conn.execute("SELECT COUNT(*) FROM geo_ambiguous_log WHERE leak_id = ?", (a,)).fetchone()[0] == 1
    assert alerts(conn) == []


def test_full_pass_does_not_change_the_reply_decision_or_raw_leaks(conn):
    conn.execute("INSERT INTO raw_leaks (source_post_id, title_raw) VALUES ('t-18', 'raw')")
    lid = revealed_leak(conn, "t-18", "customers of the shop revealed part")
    leak_analyzer.run_full(conn, WL, call=FakeLLM(full_answer(0.1, evidence="customers of the shop")))
    assert status_of(conn, lid)[0] == "revealed"
    assert conn.execute("SELECT title_raw, reply_status FROM raw_leaks").fetchone()[:] == ("raw", "not_attempted")


def test_llm_outage_leaves_revealed_leaks_for_the_next_full_run(conn):
    ids = [revealed_leak(conn, f"t-2{i}", f"customers of the shop number {i} revealed part") for i in range(4)]
    result = leak_analyzer.run_full(conn, WL, call=FakeLLM(LLMUnavailableError("allow-listed model down")))
    assert result.stopped_reason == "llm_unavailable" and result.unavailable == ids[:3]
    retry = leak_analyzer.run_full(conn, WL, call=FakeLLM(full_answer(0.1, evidence="customers of the shop number")))
    assert retry.analyzed == 4


# ---------------------------------------------------------------- audit follow-ups (D-039) ----------------------------
def test_the_revealed_part_of_a_long_post_reaches_the_full_pass_and_the_deep_analysis(conn):
    tail = "TAIL-MARKER-REVEALED-CREDENTIALS-+970599"
    long_body = ("customers of the shop in ramallah " * 800) + "\n\n[hidden content]\n" + tail
    lid = revealed_leak(conn, "t-30", long_body)
    llm = FakeLLM(full_answer(0.9, evidence="customers of the shop in ramallah"))
    leak_analyzer.run_full(conn, WL, call=llm)
    assert tail in llm.calls[0][1][1]["content"] and tail in llm.deep_calls[0][1][1]["content"]
    assert len(llm.calls[0][1][1]["content"]) < 9000


@pytest.mark.parametrize("evidence", ["........", "-- -- --", "a b c", "  ,,,,,,,,  "])
def test_punctuation_only_or_tiny_quotes_are_not_evidence(evidence):
    assert not palestine_pipeline.evidence_in_text(evidence, "text with ........ and -- -- -- and a b c in it")


def test_a_worse_full_pass_upgrades_the_alert_and_a_downgrade_flags_the_leak(conn):
    lid = revealed_leak(conn, "t-31", "customers of the shop in ramallah and the revealed part")
    leak_analyzer.run_preliminary(conn, WL, call=FakeLLM(answer(0.9, interest="high", severity_score=5)))
    assert alerts(conn) == [(lid, "palestine_leak", "normal")]
    leak_analyzer.run_full(conn, WL, call=FakeLLM(full_answer(0.95, evidence="customers of the shop in ramallah", severity_score=9)))
    assert alerts(conn) == [(lid, "palestine_leak", "critical")]  # upgraded in place, still ONE alert
    lid2 = revealed_leak(conn, "t-32", "customers of the second shop in ramallah and the revealed part")
    leak_analyzer.run_preliminary(conn, WL, call=FakeLLM(answer(0.9, interest="high")))
    leak_analyzer.run_full(conn, WL, call=FakeLLM(full_answer(0.2, evidence="customers of the second shop in ramallah")))
    flagged = conn.execute("SELECT needs_manual_attention, reply_note FROM leaks WHERE id = ?", (lid2,)).fetchone()
    assert flagged[0] == 1 and "no longer labels" in flagged[1] and any(a[0] == lid2 for a in alerts(conn))  # nothing retracted


def test_a_leak_given_up_after_repeated_unusable_answers_is_flagged_for_review(conn):
    lid = revealed_leak(conn, "t-33", "customers of the shop revealed part")
    for _ in range(3):
        leak_analyzer.run_full(conn, WL, call=FakeLLM("garbage"))
    flagged = conn.execute("SELECT needs_manual_attention, reply_note FROM leaks WHERE id = ?", (lid,)).fetchone()
    assert flagged[0] == 1 and "manual review" in flagged[1]
    assert leak_analyzer.run_full(conn, WL, call=FakeLLM(full_answer(0.1))).gave_up == [lid]


def test_alert_message_is_plain_text(conn):
    add_leak(conn, "t-34", "<script>alert(1)</script> shop", "customers in ramallah")
    leak_analyzer.run_preliminary(conn, WL, call=FakeLLM(answer(0.9, interest="high")))
    message = conn.execute("SELECT message FROM alerts").fetchone()[0]
    assert "<" not in message and ">" not in message
