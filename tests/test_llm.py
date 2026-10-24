import requests

import pytest

from core import config, llm_client
from core.llm_client import LLMUnavailableError
from core.model_health import ModelHealth


class Resp:
    def __init__(self, status):
        self.status_code = status


def http_error(status):
    return requests.HTTPError(f"HTTP {status}", response=Resp(status))


def make_health(tmp_path, clock=None):
    return ModelHealth(tmp_path / "h.db", now=(clock or (lambda: 1000.0)))


def test_active_chain_default_and_standby(monkeypatch):
    monkeypatch.delenv("DARKWATCH_LLM_CHAIN", raising=False)
    assert config.llm_text_chain() == ("nvidia/nemotron-3-super-120b-a12b", "nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-lightning-30b-a3b", "openai/gpt-oss-20b")   # D-064
    assert config.llm_primary() == "nvidia/nemotron-3-super-120b-a12b" and config.llm_sensitive_allowlist() == config.llm_text_chain()
    assert set(config.llm_standby_models()) == {"nvidia/nemotron-3.5-super-vl-120b-a12b"}


def test_known_models_keep_original_order():
    known = [m for m in config.LLM_KNOWN_MODELS]
    assert ["ultra" in known[0], "super-120b" in known[1], "lightning-30b" in known[2], "gpt-oss-20b" in known[3]] == [True] * 4


def test_reenable_standby_by_env_only(monkeypatch):
    monkeypatch.setenv("DARKWATCH_LLM_CHAIN", ",".join(config.LLM_KNOWN_MODELS[:4]))
    assert config.llm_text_chain() == config.LLM_KNOWN_MODELS[:4]
    assert config.llm_standby_models() == (config.LLM_KNOWN_MODELS[4],)


def test_tools_default_to_active_models_only(monkeypatch):
    from tools import test_models
    monkeypatch.delenv("DARKWATCH_LLM_CHAIN", raising=False)
    assert test_models.active_and_standby(False) == list(config.LLM_ACTIVE_CHAIN_DEFAULT)
    assert set(test_models.active_and_standby(True)) == set(config.LLM_KNOWN_MODELS)


def test_chain_configurable(monkeypatch):
    monkeypatch.setenv("DARKWATCH_LLM_CHAIN", "b/model-2, a/model-1")
    assert config.llm_text_chain() == ("b/model-2", "a/model-1")


def test_all_fail_walks_chain_three_attempts_each(tmp_path):
    calls, sleeps = [], []

    def failing(base, model, msgs, mt, to):
        calls.append(model)
        raise requests.ConnectionError("down")
    chain = ["m1", "m2", "m3", "m4"]
    with pytest.raises(LLMUnavailableError):
        llm_client.call_llm("m1", [], sensitive=False, chain=chain, transport=failing, sleep=sleeps.append, health=make_health(tmp_path))
    assert calls == [m for m in chain for _ in range(3)]
    assert len(sleeps) == 8  # 2 sleeps per model, none after the last attempt
    assert 1 <= sleeps[0] <= 2 and 2 <= sleeps[1] <= 3  # backoff grows: 2**attempt + jitter


def test_falls_through_to_next_model(tmp_path):
    def transport(base, model, msgs, mt, to):
        if model == "m1":
            raise http_error(500)
        return "hello"
    assert llm_client.call_llm("m1", [], sensitive=False, chain=["m1", "m2"], transport=transport,
                               sleep=lambda s: None, health=make_health(tmp_path)) == "hello"


def test_model_is_required(tmp_path):
    with pytest.raises(ValueError):
        llm_client.call_llm("", [], sensitive=False, transport=lambda *a: "x", health=make_health(tmp_path))


def test_requested_model_first_then_rest_of_chain(tmp_path):
    seen = []

    def transport(base, model, msgs, mt, to):
        seen.append(model)
        raise http_error(500)
    with pytest.raises(LLMUnavailableError):
        llm_client.call_llm("m2", [], sensitive=False, chain=["m1", "m2", "m3"], transport=transport, sleep=lambda s: None,
                            health=make_health(tmp_path), attempts=1)
    assert seen == ["m2", "m1", "m3"]


def test_circuit_breaker_skips_dead_model_then_retries_after_cooldown(tmp_path):
    clock = [1000.0]
    health = ModelHealth(tmp_path / "h.db", now=lambda: clock[0])
    health.record_failure("m1", "rate_limit")
    health.record_failure("m1", "rate_limit")  # 2 strikes -> 60 s cooldown
    assert not health.is_available("m1")
    seen = []
    llm_client.call_llm("m1", [], sensitive=False, chain=["m1", "m2"], transport=lambda b, m, *a: seen.append(m) or "ok",
                        health=health, sleep=lambda s: None)
    assert seen == ["m2"]
    clock[0] += 61
    assert health.is_available("m1")
    health.record_success("m1")
    assert health.is_available("m1")


def test_empty_reply_is_recorded_but_does_not_sideline_a_model_by_itself(tmp_path):
    health = make_health(tmp_path)

    def transport(base, model, msgs, mt, to):
        if model == "m1":
            raise llm_client.EmptyReply("empty content")
        return "fine"
    assert llm_client.call_llm("m1", [], sensitive=False, chain=["m1", "m2"], transport=transport, health=health, sleep=lambda s: None) == "fine"
    assert health.is_available("m1")
    from core import db
    row = db.connect(tmp_path / "h.db").execute("SELECT consecutive_failures, status FROM model_health WHERE model='m1'").fetchone()
    assert tuple(row) == (1, "healthy")           # D-094: an empty reply IS recorded now (kind `empty`), but one refusal never takes a model out


def test_health_fails_open(tmp_path):
    health = ModelHealth(tmp_path / "no_such_dir" / "x" / "\0bad.db")
    assert health.is_available("m1")
    health.record_failure("m1")  # must not raise


def test_compare_tool_parses_and_reports(capsys):
    from tools import compare_models as cm
    assert cm.parse_signal('```json\n{"palestine_flag": true, "palestine_confidence": 0.9}\n```') == (True, "PS 0.90")
    assert cm.parse_signal('{"palestine_flag": "yes", "palestine_confidence": 0.9}')[0] is False
    assert cm.parse_signal("sorry, I cannot") == (False, "-")

    def fake(base, model, msgs, mt, to):
        if model == "bad":
            raise requests.ConnectionError("x")
        return '{"palestine_flag": false, "palestine_confidence": 0.1, "israel_signal_flag": false, "reasoning": "r"}'
    results = cm.compare(["good", "bad"], transport=fake)
    cm.print_tables(results)
    out = capsys.readouterr().out
    assert "5/5" in out and "ERR ConnectionError" in out and len(cm.SAMPLES) == 5


def test_404_and_402_skip_retries(tmp_path):
    calls = []

    def transport(base, model, msgs, mt, to):
        calls.append(model)
        if model == "m1":
            raise http_error(404)
        if model == "m2":
            raise http_error(402)
        return "ok"
    out = llm_client.call_llm("m1", [], sensitive=False, chain=["m1", "m2", "m3"], transport=transport,
                              sleep=lambda s: None, health=make_health(tmp_path))
    assert out == "ok" and calls == ["m1", "m2", "m3"]


# ---- D-017: real leak text only to allow-listed models --------------------------------------------------
ALLOWED = "nvidia/nemotron-3-super-120b-a12b"


def test_sensitive_text_never_reaches_a_model_outside_the_allow_list(tmp_path, monkeypatch):
    monkeypatch.delenv("DARKWATCH_LLM_SENSITIVE_ALLOW", raising=False)
    seen = []

    def transport(base, model, msgs, mt, to):
        seen.append(model)
        if model == ALLOWED:
            raise requests.ConnectionError("allow-listed model is down")
        return "reply from a non-allow-listed model"
    with pytest.raises(LLMUnavailableError):
        llm_client.call_llm(ALLOWED, [], chain=[ALLOWED, "other/not-allowed-model"], transport=transport,
                            sleep=lambda s: None, health=make_health(tmp_path))
    assert set(seen) == {ALLOWED}  # three attempts on the allowed model, the model outside the list is never contacted


def test_sensitive_is_the_default_and_synthetic_text_may_use_the_whole_chain(tmp_path, monkeypatch):
    monkeypatch.delenv("DARKWATCH_LLM_SENSITIVE_ALLOW", raising=False)

    def transport(base, model, msgs, mt, to):
        if model == ALLOWED:
            raise requests.ConnectionError("down")
        return "ok"
    with pytest.raises(LLMUnavailableError):  # default = sensitive
        llm_client.call_llm(ALLOWED, [], chain=[ALLOWED, "openai/gpt-oss-20b"], transport=transport,
                            sleep=lambda s: None, health=make_health(tmp_path))
    assert llm_client.call_llm(ALLOWED, [], sensitive=False, chain=[ALLOWED, "openai/gpt-oss-20b"], transport=transport,
                               sleep=lambda s: None, health=make_health(tmp_path)) == "ok"


def test_sensitive_without_any_allow_listed_model_in_chain_fails_without_calls(tmp_path):
    calls = []
    with pytest.raises(LLMUnavailableError):
        llm_client.call_llm("other/not-allowed-model", [], chain=["other/not-allowed-model"],
                            transport=lambda *a: calls.append(a) or "x", health=make_health(tmp_path))
    assert not calls


def test_allow_list_is_configurable_by_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DARKWATCH_LLM_SENSITIVE_ALLOW", "m9")
    assert llm_client.call_llm("m9", [], chain=["m9"], transport=lambda *a: ("fine", "m9"), health=make_health(tmp_path)) == "fine"
