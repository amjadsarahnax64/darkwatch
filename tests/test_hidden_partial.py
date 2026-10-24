"""D-081: a post whose body is hidden is analysed by the MODEL on what is visible (title, visible text, author, date, URL words), never with the site's notice,
with an explicit 'do not invent' instruction, stored as a normal but PARTIAL analysis, with the normal (labelled) alert for a Palestinian signal. A scripted fake model; synthetic text."""
import pytest

from core import db, dedup, hidden_placeholder as hp, leak_analyzer, llm_client, reply_filter
from tests.test_phase8 import FakeLLM, answer

NOTICE = "Hidden Content\nYou must reply to this thread to view this content or\nupgrade your account.\nNote: Upgrade your account to see all hidden content on every post without replying."
WL = [{"name": "paltel", "aliases": [], "type": "telecom", "hint_only": False}]


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "a.db"
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def add(conn, ext, title, body, actor="someuser", url="http://127.0.0.1:8765/Thread-Example-Shop-Database"):
    return conn.execute("INSERT INTO leaks (site_id, external_id, title, description, actor, raw_url, origin, published_at) VALUES (?,?,?,?,?,?,?,?)",
                        (dedup.ensure_site(conn), ext, title, body, actor, url, "live", "2026-10-23 21:00:00")).lastrowid


def prompt(llm):
    return llm.calls[0][1][1]["content"]


def test_the_model_sees_the_visible_part_and_the_hidden_instruction_but_never_the_notice(conn):
    add(conn, "a", "Neutral Shop Database", "Neutral Shop Database\n" + NOTICE)
    llm = FakeLLM([answer(0.02)])
    res = leak_analyzer.run_preliminary(conn, [], call=llm)
    assert res.analyzed == 1 and len(llm.calls) == 1
    system, user = llm.calls[0][1][0]["content"], prompt(llm)
    assert "HIDDEN by the site" in system and "Never invent" in system
    assert "Neutral Shop Database" in user and "Author: someuser" in user and "Date: 2026-10-23 21:00:00" in user and "URL words: Example Shop Database" in user
    for banned in ("must reply to this thread", "upgrade your account", "hidden content on every post"):
        assert banned not in (system + user).lower()
    assert llm.calls[0][2].get("sensitive") is True


def test_the_analysis_is_normal_but_marked_partial(conn):
    lid = add(conn, "a", "Neutral Shop Database", NOTICE)
    llm = FakeLLM([answer(0.02, summary="a shop database", evidence="Neutral Shop Database")])
    leak_analyzer.run_preliminary(conn, [], call=llm)
    row = conn.execute("SELECT * FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()
    assert row["pass_type"] == "preliminary" and row["category"] == "customer data" and row["model_used"] is not None
    assert row["summary"].startswith(hp.PARTIAL_MARK) and row["evidence"].startswith(hp.PARTIAL_MARK) and "a shop database" in row["summary"]
    assert row["needs_reanalysis"] == int(row["model_used"] != "nvidia/nemotron-3-super-120b-a12b")
    assert conn.execute("SELECT hidden_content_status FROM leaks WHERE id = ?", (lid,)).fetchone()[0] == reply_filter.ARCHIVED


def test_a_fallback_model_makes_it_degraded_by_the_normal_rule(conn):
    lid = add(conn, "a", "Neutral Shop Database", NOTICE)

    class Reply(str):
        model_used = "nvidia/nemotron-3-ultra-550b-a55b"
    leak_analyzer.run_preliminary(conn, [], call=lambda *a, **k: Reply(answer(0.02)))
    row = conn.execute("SELECT model_used, needs_reanalysis FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()
    assert (row[0], row[1]) == ("nvidia/nemotron-3-ultra-550b-a55b", 1)


@pytest.mark.parametrize("title,author,url", [
    ("Ramallah Customers Database shop.ps", "u1", "http://127.0.0.1:8765/Thread-Ramallah-Customers"),
    ("قاعدة بيانات عملاء شركة في رام الله", "u2", "http://127.0.0.1:8765/Thread-Database"),
])
def test_a_palestinian_looking_title_gives_the_normal_alert_labelled_as_partial(conn, title, author, url):
    lid = add(conn, "p", title, NOTICE, actor=author, url=url)
    llm = FakeLLM([answer(0.95, interest="high", summary="customer data of a Palestinian shop", evidence=title[:20])])
    res = leak_analyzer.run_preliminary(conn, [], call=llm)
    assert res.analyzed == 1
    alert = conn.execute("SELECT * FROM alerts WHERE leak_id = ?", (lid,)).fetchone()
    assert alert["alert_type"] == "palestine_leak" and "from title/visible text only, content hidden" in alert["message"]
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE leak_id = ?", (lid,)).fetchone()[0] == 1
    deep = conn.execute("SELECT cause_analysis FROM palestine_deep_analysis WHERE leak_id = ?", (lid,)).fetchone()
    assert deep and deep[0].startswith(hp.PARTIAL_MARK)
    assert "HIDDEN by the site" in llm.deep_calls[0][1][0]["content"]
    assert not any(b in llm.deep_calls[0][1][1]["content"].lower() for b in ("must reply to this thread", "upgrade your account"))
    assert conn.execute("SELECT hidden_content_status FROM leaks WHERE id = ?", (lid,)).fetchone()[0] == "queued"


def test_a_watchlist_name_in_the_title_still_queues_by_the_usual_rule(conn):
    lid = add(conn, "w", "Paltel customers database", NOTICE)
    leak_analyzer.run_preliminary(conn, WL, call=FakeLLM([answer(0.1)]))
    assert tuple(conn.execute("SELECT hidden_content_status, reply_layer FROM leaks WHERE id = ?", (lid,)).fetchone()) == ("queued", "a_confirmed")


def test_an_empty_title_and_no_visible_text_is_the_only_case_without_a_model(conn):
    lid = add(conn, "e", "", NOTICE)
    llm = FakeLLM([answer(0.9)])
    leak_analyzer.run_preliminary(conn, [], call=llm)
    assert llm.calls == []
    assert tuple(conn.execute("SELECT category, model_used FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()) == ("hidden content only", None)
    assert hp.nothing_visible("", NOTICE) and not hp.nothing_visible("x", NOTICE) and not hp.nothing_visible("", "Some text\n" + NOTICE) and not hp.nothing_visible("", "plain text")


def test_visible_text_without_a_title_goes_to_the_model(conn):
    add(conn, "v", "", "A short line that is visible\n" + NOTICE)
    llm = FakeLLM([answer(0.1)])
    leak_analyzer.run_preliminary(conn, [], call=llm)
    assert len(llm.calls) == 1 and "A short line that is visible" in prompt(llm)


def test_a_model_that_ignores_the_instruction_is_still_stored_as_partial(conn):
    lid = add(conn, "m", "Neutral Shop Database", NOTICE)
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.1, summary="the hidden table has 10k rows")]))
    assert conn.execute("SELECT summary FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()[0].startswith(hp.PARTIAL_MARK)


def test_a_revealed_leak_is_not_partial():
    assert not hp.partial(NOTICE + "\n\n[hidden content]\nthe revealed text", "revealed")
    assert hp.partial(NOTICE, "pending") and hp.partial(NOTICE, "queued")


def test_the_reevaluation_tool_runs_the_model_only_with_use_model_and_apply(conn, tmp_path, capsys, monkeypatch):
    from tools import reevaluate_hidden
    path = str(tmp_path / "a.db")
    blank = add(conn, "t-1", "", NOTICE)
    code_only = add(conn, "t-2", "Neutral Shop Database", NOTICE)
    conn.commit()
    leak_analyzer.analyze_placeholder_only(conn, conn.execute("SELECT * FROM leaks WHERE id = ?", (code_only,)).fetchone(), [])      # an earlier code-only row
    conn.execute("UPDATE leaks SET hidden_content_status='skipped_low_interest', reply_layer='archive' WHERE id = ?", (code_only,))
    conn.commit()
    fake = FakeLLM([answer(0.95, interest="high")])
    monkeypatch.setattr(llm_client, "call_llm", fake)
    assert reevaluate_hidden.main(["--db", path, "--use-model", "--leak", "t-2"]) == 0                     # dry run
    assert fake.calls == [] and "code_only_analysis" in capsys.readouterr().out
    assert reevaluate_hidden.main(["--db", path, "--use-model", "--apply", "--leak", "t-2"]) == 0
    out = capsys.readouterr().out
    assert len(fake.calls) == 1 and "partial_marker=True" in out and "model_used=" in out and "Neutral Shop" not in out.split("APPLIED")[0].split("->", 1)[-1]
    rows = conn.execute("SELECT model_used, summary FROM leak_analysis WHERE leak_id = ? ORDER BY id", (code_only,)).fetchall()
    assert rows[0][0] is None and rows[-1][0] is not None and hp.is_partial_summary(rows[-1][1])
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis WHERE leak_id = ?", (blank,)).fetchone()[0] == 0
    assert tuple(conn.execute("SELECT hidden_content_status, reply_layer FROM leaks WHERE id = ?", (code_only,)).fetchone()) == ("queued", "b_palestine")   # the model's decision applied (usual rules)
    n = len(fake.calls)
    reevaluate_hidden.main(["--db", path, "--use-model", "--apply", "--leak", "t-2"])
    assert len(fake.calls) == n


def test_if_the_model_is_unavailable_the_previous_reply_status_is_restored(conn):
    lid = add(conn, "u", "Neutral Shop Database", NOTICE)
    leak_analyzer.analyze_placeholder_only(conn, conn.execute("SELECT * FROM leaks WHERE id = ?", (lid,)).fetchone(), [])
    conn.execute("UPDATE leaks SET hidden_content_status='skipped_low_interest', reply_layer='archive' WHERE id = ?", (lid,))
    conn.commit()

    def down(*a, **k):
        raise llm_client.LLMUnavailableError("proxy down")
    out = leak_analyzer.reanalyze_code_only(conn, conn.execute("SELECT * FROM leaks WHERE id = ?", (lid,)).fetchone(), [], call=down)
    assert out.status == "unavailable"
    assert tuple(conn.execute("SELECT hidden_content_status, reply_layer FROM leaks WHERE id = ?", (lid,)).fetchone()) == ("skipped_low_interest", "archive")


def test_the_dashboard_marks_partial_leaks_on_the_leak_urgent_and_alerts_pages(conn, tmp_path):
    from dashboard.app import create_app
    lid = add(conn, "p", "Ramallah Customers Database shop.ps", NOTICE)
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.95, interest="high", evidence="Ramallah")]))
    conn.commit()
    client = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path)).test_client()
    badge = "PARTIAL: from title/visible text only, content hidden"
    for url in (f"/leaks/{lid}", "/urgent", "/alerts"):
        assert badge in client.get(url).get_data(as_text=True), url
    assert "PARTIAL (hidden content not seen)" in client.get(f"/leaks/{lid}").get_data(as_text=True)


# ---- D-082: no certainty about what was not seen
def test_a_partial_negative_stores_the_confidence_as_unknown_and_states_the_visible_only_conclusion(conn):
    lid = add(conn, "n", "Neutral Shop Database", NOTICE)
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.0, summary="This is definitely and exclusively a non-Palestinian database", palestine_reasoning="entirely foreign",
                                                                    evidence="completely unrelated")]))
    row = conn.execute("SELECT * FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()
    assert row["palestine_confidence"] is None and row["palestine_flag"] == 0 and row["geo_classification"] == "not_applicable"
    assert row["summary"].startswith(hp.PARTIAL_MARK + hp.PARTIAL_NO_SIGNAL)
    for text in (row["summary"], row["evidence"], row["palestine_reasoning"]):
        assert not any(w in text.lower() for w in ("exclusively", "definitely", "entirely", "completely", "certainly"))


def test_a_partial_positive_keeps_its_number_and_says_visible_part_only(conn):
    lid = add(conn, "p", "Ramallah Customers Database shop.ps", NOTICE)
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.95, interest="high", summary="clearly Palestinian", evidence="Ramallah")]))
    row = conn.execute("SELECT * FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()
    assert row["palestine_confidence"] == 0.95 and row["palestine_flag"] == 1 and row["summary"].startswith(hp.PARTIAL_MARK + hp.PARTIAL_SIGNAL)


def test_the_model_instruction_forbids_absolute_words_and_the_code_filters_them_anyway():
    assert "Never use absolute words" in hp.HIDDEN_NOTE and "visible part" in hp.HIDDEN_NOTE
    assert hp.soften("It is exclusively Israeli, definitely 100% foreign and completely safe") == "It is Israeli, foreign and safe"
    assert "certainly" not in hp.soften("certainly not") and hp.soften("ordinary text") == "ordinary text"


def test_the_code_only_row_has_an_unknown_confidence_too(conn):
    lid = add(conn, "e", "", NOTICE)
    leak_analyzer.run_preliminary(conn, [], call=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no model")))
    assert conn.execute("SELECT palestine_confidence FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()[0] is None


def test_the_dashboard_says_n_a_partial_instead_of_zero(conn, tmp_path):
    from dashboard.app import create_app
    lid = add(conn, "d", "Neutral Shop Database", NOTICE)
    leak_analyzer.run_preliminary(conn, [], call=FakeLLM([answer(0.0)]))
    conn.commit()
    page = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(tmp_path)).test_client().get(f"/leaks/{lid}").get_data(as_text=True)
    assert "n/a (partial: the hidden content was not seen)" in page and "confidence 0.0" not in page and "No Palestinian indicator in the visible part" in page
