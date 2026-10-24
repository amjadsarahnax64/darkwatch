"""D-064: real leak text may go to the chain super (primary) -> ultra -> lightning -> gpt-oss, in that order, exact names. Scripted fakes for every combination."""
import json
import sqlite3

import pytest
import requests

from adapters.darkforums.thread_scraper import ThreadData
from core import block_detector, config, db, dedup, leak_analyzer, llm_client, watchlist
from core.model_health import ModelHealth

P, U, L, G = config.LLM_ACTIVE_CHAIN_DEFAULT
GOOD = json.dumps({"palestine_confidence": 0.9, "palestine_reasoning": "x", "israel_signal_flag": False, "israel_signal_confidence": 0.0, "geo_ambiguous": False, "category": "c",
                   "severity_score": 5, "sector_tag": "s", "countries": [], "companies_mentioned": [], "data_types": [], "summary": "s", "evidence": "q", "reply_interest": "low"})


class Resp:
    def __init__(self, status):
        self.status_code = status


def http(status):
    return requests.HTTPError(f"HTTP {status}", response=Resp(status))


class Script:
    """transport(base, model, msgs, max_tokens, timeout) driven by {model: action}; action = text | Exception | (text, returned_name) | callable."""
    def __init__(self, actions):
        self.actions, self.calls = actions, []

    def __call__(self, base, model, msgs, mt, to):
        self.calls.append(model)
        a = self.actions.get(model, http(503))
        a = a() if callable(a) else a
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, tuple) else (a, model)


@pytest.fixture
def health(tmp_path):
    return ModelHealth(tmp_path / "h.db")


def call(script, health, **kw):
    return llm_client.call_llm(P, [], chain=list(config.LLM_ACTIVE_CHAIN_DEFAULT), transport=script, sleep=lambda s: None, health=health, **kw)


def test_defaults_are_the_four_names_in_the_owners_order():
    assert (P, U, L, G) == ("nvidia/nemotron-3-super-120b-a12b", "nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-lightning-30b-a3b", "openai/gpt-oss-20b")
    assert config.llm_sensitive_allowlist() == config.LLM_ACTIVE_CHAIN_DEFAULT and config.llm_primary() == P


def test_first_model_answers(health):
    s = Script({P: "ok"})
    out = call(s, health)
    assert out == "ok" and out.model_used == P and s.calls == [P]


@pytest.mark.parametrize("down,answers,expected_order", [
    ({P: http(429)}, U, [P, U]),                       # D-066: a 429 is never retried on the same model
    ({P: http(429), U: http(503)}, L, [P, U, U, U, L]),
    ({P: http(429), U: http(503), L: requests.Timeout("t")}, G, [P] + [U] * 3 + [L] * 3 + [G]),
])
def test_fallback_walks_the_chain_in_order_without_skipping(health, down, answers, expected_order):
    s = Script({**down, answers: "reply"})
    out = call(s, health)
    assert out.model_used == answers and s.calls == expected_order


def test_retries_are_bounded_with_growing_backoff_never_a_tight_loop(health):
    sleeps = []
    s = Script({})
    with pytest.raises(llm_client.LLMUnavailableError):
        llm_client.call_llm(P, [], chain=list(config.LLM_ACTIVE_CHAIN_DEFAULT), transport=s, sleep=sleeps.append, health=health)
    assert len(s.calls) == 4 * config.LLM_ATTEMPTS_PER_MODEL and len(sleeps) == 4 * (config.LLM_ATTEMPTS_PER_MODEL - 1)
    assert all(b >= 1 for b in sleeps) and sleeps[1] > 1.5          # 2**attempt (+ jitter): grows


def test_all_four_down_is_unavailable_not_a_label(health):
    with pytest.raises(llm_client.LLMUnavailableError, match="all models failed"):
        call(Script({}), health)


@pytest.mark.parametrize("position,returned", [(P, U), (U, "someone/else"), (L, None), (G, ""), (P, P.upper() + "x")])
def test_a_wrong_or_missing_returned_name_fails_closed_at_any_position(tmp_path, health, monkeypatch, position, returned):
    flag = tmp_path / "KILL_LLM_MISMATCH.flag"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    order = list(config.LLM_ACTIVE_CHAIN_DEFAULT)
    actions = {m: http(503) for m in order[: order.index(position)]}
    actions[position] = ("leak reply", returned)
    s = Script(actions)
    with pytest.raises(llm_client.ModelMismatchError):
        call(s, health)
    later = order[order.index(position) + 1:]
    assert flag.exists() and s.calls[-1] == position and not set(s.calls) & set(later)
    with pytest.raises(llm_client.ModelMismatchError):                  # and nothing is sent until the owner clears the flag
        call(Script({P: "x"}), health)


def test_invalid_json_moves_to_the_next_model_without_charging_health(health):
    s = Script({P: "not json at all", U: "{broken", L: GOOD})
    out = call(s, health, validator=lambda t: bool(leak_analyzer.parse_analysis(t)))
    assert out.model_used == L and s.calls == [P, U, L] and health.is_available(P) and health.is_available(U)


def test_all_invalid_is_a_content_failure_of_the_item_not_an_outage(health):
    s = Script({m: "no json" for m in config.LLM_ACTIVE_CHAIN_DEFAULT})
    with pytest.raises(llm_client.LLMContentError):
        call(s, health, validator=lambda t: bool(leak_analyzer.parse_analysis(t)))
    assert len(s.calls) == 4


def test_a_hung_call_is_cut_by_the_attempt_limit_and_the_chain_moves_on(tmp_path, health, monkeypatch):
    import time
    monkeypatch.setattr(config, "LLM_TIMEOUT_S", 1)
    done = []

    def hang():
        time.sleep(30)
    s = Script({P: hang, U: "fine"})
    t0 = time.time()
    out = llm_client.call_llm(P, [], chain=[P, U], transport=s, sleep=lambda x: None, health=health, attempts=1)
    assert out.model_used == U and time.time() - t0 < 20


def test_a_stop_flag_stops_before_any_text_is_sent(tmp_path, health, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "BLOCKED.flag").write_text("x")
    s = Script({P: "x"})
    with pytest.raises(block_detector.BlockedError):
        call(s, health)
    assert s.calls == []


def test_an_empty_allow_list_refuses(monkeypatch, health):
    monkeypatch.setenv("DARKWATCH_LLM_SENSITIVE_ALLOW", "none")
    assert config.llm_sensitive_allowlist() == ()
    s = Script({P: "x"})
    with pytest.raises(llm_client.LLMUnavailableError, match="no allow-listed"):
        call(s, health)
    assert s.calls == []


# ---- analyzer level: label stores the model that produced it; degraded when not primary ----------------------------------------------------------------
@pytest.fixture
def conn(tmp_path):
    db.init_db(tmp_path / "t.db")
    c = db.connect(tmp_path / "t.db")
    c.row_factory = sqlite3.Row
    site = dedup.ensure_site(c)
    for i in range(3):
        dedup.store_thread(c, site, ThreadData(f"t-{i}", str(i), f"http://127.0.0.1:8765/Thread-{i}", f"leak {i}", body_text="customers from Ramallah +970599123456"))
    yield c
    c.close()


def analyzer_call(script, health):
    return lambda model, messages, max_tokens, sensitive=True, **kw: llm_client.call_llm(model, messages, max_tokens, sensitive=sensitive, transport=script, sleep=lambda s: None, health=health, **kw)


def test_label_from_the_primary_is_not_degraded_and_from_the_third_model_is(conn, health):
    r = leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: GOOD}), health))
    assert r.analyzed == 3
    assert {(a["model_used"], a["needs_reanalysis"]) for a in conn.execute("SELECT * FROM leak_analysis")} == {(P, 0)}
    conn.execute("DELETE FROM leak_analysis")
    conn.commit()
    conn.execute("UPDATE leaks SET hidden_content_status = 'pending'")
    conn.commit()
    r = leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: http(429), U: http(503), L: GOOD}), ModelHealth(conn.execute("PRAGMA database_list").fetchone()[2] + ".h3")))     # fresh breaker state (the first run left U/L/G in cooldown: correct)
    assert r.analyzed >= 1
    rows = {(a["model_used"], a["needs_reanalysis"]) for a in conn.execute("SELECT * FROM leak_analysis")}
    assert rows <= {(L, 1), (P, 0)} and (L, 1) in rows


def test_all_four_down_leaves_every_leak_pending_with_no_label_no_duplicate(conn, health):
    r = leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({}), health))
    assert r.analyzed == 0 and len(r.unavailable) >= 1 and r.stopped_reason == "llm_unavailable"
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM leaks WHERE hidden_content_status = 'pending'").fetchone()[0] == 3
    r2 = leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: GOOD}), ModelHealth(conn.execute("PRAGMA database_list").fetchone()[2] + ".h2")))
    assert r2.analyzed == 3 and conn.execute("SELECT COUNT(*) FROM leak_analysis").fetchone()[0] == 3     # recovery: each leak analysed exactly once


def test_reanalysis_is_primary_only_upgrade_only_and_clears_the_degraded_flag(conn, health, tmp_path):
    low = json.dumps({**json.loads(GOOD), "palestine_confidence": 0.1, "israel_signal_flag": True, "israel_signal_confidence": 0.9})
    leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: http(429), U: http(503), L: low}), health))
    assert {(a["model_used"], a["needs_reanalysis"], a["geo_classification"]) for a in conn.execute("SELECT * FROM leak_analysis")} == {(L, 1, "israel_only")}
    assert len(leak_analyzer.degraded_rows(conn)) == 3
    # the primary is back and says 'palestine' -> the label is UPGRADED
    h2 = ModelHealth(conn.execute("PRAGMA database_list").fetchone()[2] + ".h4")
    s = Script({P: GOOD})
    r = leak_analyzer.reanalyze_degraded(conn, call=analyzer_call(s, h2))
    assert r.analyzed == 3 and set(s.calls) == {P}                                  # ONLY the primary was asked
    assert leak_analyzer.degraded_rows(conn) == []
    latest = conn.execute("SELECT geo_classification, model_used, needs_reanalysis FROM leak_analysis WHERE id IN (SELECT MAX(id) FROM leak_analysis GROUP BY leak_id)").fetchall()
    assert {tuple(x) for x in latest} == {("palestine", P, 0)}


def test_reanalysis_never_lowers_a_label_and_flags_the_leak(conn, health):
    leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: http(429), U: http(503), L: GOOD}), health))
    assert {a["geo_classification"] for a in conn.execute("SELECT * FROM leak_analysis")} == {"palestine"}
    low = json.dumps({**json.loads(GOOD), "palestine_confidence": 0.05, "israel_signal_flag": False})
    h2 = ModelHealth(conn.execute("PRAGMA database_list").fetchone()[2] + ".h5")
    leak_analyzer.reanalyze_degraded(conn, call=analyzer_call(Script({P: low}), h2))
    assert {a["geo_classification"] for a in conn.execute("SELECT * FROM leak_analysis")} == {"palestine"}          # no lower row was stored
    assert conn.execute("SELECT COUNT(*) FROM leaks WHERE needs_manual_attention = 1 AND reply_note LIKE '%LOWER label%'").fetchone()[0] == 3
    assert leak_analyzer.degraded_rows(conn) == []


def test_reanalysis_stops_after_three_outages_and_keeps_the_labels_degraded(conn, health):
    leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: http(429), U: http(503), L: GOOD}), health))
    h2 = ModelHealth(conn.execute("PRAGMA database_list").fetchone()[2] + ".h6")
    r = leak_analyzer.reanalyze_degraded(conn, call=analyzer_call(Script({}), h2))
    assert r.stopped_reason == "llm_unavailable" and len(leak_analyzer.degraded_rows(conn)) == 3


def test_requeue_tool_is_a_dry_run_by_default(conn, tmp_path, capsys):
    from tools import requeue_degraded
    leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: http(429), U: http(503), L: GOOD}), ModelHealth(tmp_path / "hx.db")))
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    assert requeue_degraded.main(["--db", path]) == 0
    assert "degraded labels: 3" in capsys.readouterr().out and len(leak_analyzer.degraded_rows(conn)) == 3


def test_dashboard_overview_shows_waiting_and_degraded(conn, tmp_path):
    import urllib.request
    from dashboard.server import RunningDashboard
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    with RunningDashboard(path, str(tmp_path), port=0) as d:
        body = urllib.request.urlopen(d.url + "/").read().decode()
    assert "waiting for analysis" in body and "degraded label" in body


def test_audit_M2_a_lower_primary_answer_keeps_the_label_but_does_not_clear_the_review_mark(conn, health):
    leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: http(429), U: http(503), L: GOOD}), health))
    low = json.dumps({**json.loads(GOOD), "palestine_confidence": 0.05, "israel_signal_flag": False})
    leak_analyzer.reanalyze_degraded(conn, call=analyzer_call(Script({P: low}), ModelHealth(conn.execute("PRAGMA database_list").fetchone()[2] + ".h7")))
    assert {r[0] for r in conn.execute("SELECT needs_reanalysis FROM leak_analysis")} == {2}              # kept, NOT confirmed
    assert leak_analyzer.degraded_rows(conn) == []                                                         # not re-asked in a loop


def test_audit_M1_the_degraded_mark_is_cleared_in_the_same_transaction_as_the_new_row(conn, health, monkeypatch):
    leak_analyzer.run_preliminary(conn, call=analyzer_call(Script({P: http(429), U: http(503), L: GOOD}), health))
    real = leak_analyzer.palestine_pipeline.run_pipeline

    def boom(*a, **k):
        raise RuntimeError("crash after the insert")
    monkeypatch.setattr(leak_analyzer.palestine_pipeline, "run_pipeline", boom)
    leak_analyzer.reanalyze_degraded(conn, call=analyzer_call(Script({P: GOOD}), ModelHealth(conn.execute("PRAGMA database_list").fetchone()[2] + ".h8")))
    rows = conn.execute("SELECT model_used, needs_reanalysis FROM leak_analysis ORDER BY id").fetchall()
    assert all(not (m == L and n == 0 and not any(x[0] == P for x in rows)) for m, n in rows)            # the old row is only unflagged together with a primary row
    assert any(m == P and n == 0 for m, n in rows) or all(n == 1 for m, n in rows if m == L)


def test_audit_M4_dryrun_never_swallows_an_alert_while_the_gate_is_open(tmp_path, monkeypatch):
    from core import discord_notify, site_guard
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    monkeypatch.setenv("DARKWATCH_DISCORD_MODE", "dryrun")
    monkeypatch.setenv("DARKWATCH_DISCORD_DRYRUN_FILE", str(tmp_path / "d.txt"))
    assert discord_notify.send_alert_status("x") == (False, "dry-run refused: gate open") and not (tmp_path / "d.txt").exists()


def test_audit_M5_wrapper_refused_while_the_gate_is_open_and_the_gate_check_rejects_the_switches(tmp_path, monkeypatch):
    from core import agent_runner, site_guard
    from tools import open_pilot_gate
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    monkeypatch.setenv("DARKWATCH_LINK_WRAPPER", "unshare -rn")
    with pytest.raises(agent_runner.AgentRunnerError):
        agent_runner.run_worker("link", str(tmp_path / "d.db"), data_dir=tmp_path, runner=lambda *a, **k: None)
    ok, text = open_pilot_gate.check_env_clean()
    assert not ok and "DARKWATCH_LINK_WRAPPER" in text
    monkeypatch.delenv("DARKWATCH_LINK_WRAPPER")
    assert open_pilot_gate.check_env_clean()[0]


def test_audit_M5_link_sandbox_refuses_outside_an_empty_network_namespace(tmp_path):
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "tools/link_sandbox.py", "--hosts", str(tmp_path / "h"), "--", "true"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "empty network namespace" in r.stderr


def test_audit_L1_a_validator_returning_none_is_an_unusable_answer(health):
    s = Script({P: "x", U: "y"})
    out = call(s, health, validator=lambda t: None if t == "x" else True)
    assert out.model_used == U
