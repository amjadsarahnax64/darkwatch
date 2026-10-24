"""Hardening L3 (mutation testing): LLM client decisions (allow-list, health bookkeeping, error classes) and pinned owner numbers."""
import pytest
import requests

from core import config, geo, llm_client
from core.llm_client import LLMUnavailableError

ALLOWED = "nvidia/nemotron-3-super-120b-a12b"


class RecordingHealth:
    def __init__(self): self.events = []
    def is_available(self, model): return True
    def record_success(self, model): self.events.append(("ok", model))
    def record_failure(self, model, kind="other", error="", item_key=None): self.events.append(("fail", model, kind))


class _R:
    def __init__(self, s): self.status_code = s


def http_error(status):
    return requests.HTTPError(f"HTTP {status}", response=_R(status))


def test_success_and_each_failure_are_reported_to_the_health_tracker():
    # LC12, LC13
    health = RecordingHealth()
    calls = []

    def transport(base, model, msgs, mt, to):
        calls.append(model)
        if len(calls) == 1:
            raise http_error(500)
        return "answer"
    out = llm_client.call_llm("m1", [], sensitive=False, chain=["m1"], transport=transport, health=health, sleep=lambda s: None)
    assert out == "answer" and health.events == [("fail", "m1", "server"), ("ok", "m1")]


def test_status_codes_map_to_the_documented_error_kinds():
    # LC18, LC19
    assert [llm_client._kind_for_status(s) for s in (404, 402, 429, 500, 503, 400, 401)] == [
        "not_found", "payment", "rate_limit", "server", "server", "other", "other"]
    assert llm_client._classify(requests.Timeout()) == "timeout" and llm_client._classify(requests.ConnectionError()) == "connection"
    assert llm_client._classify(ValueError()) == "other"


def test_an_empty_reply_is_not_retried_on_the_same_model_but_the_next_model_is_tried():
    # LC15
    seen = []

    def transport(base, model, msgs, mt, to):
        seen.append(model)
        if model == "m1":
            raise llm_client.EmptyReply("empty content")
        return "fine"
    assert llm_client.call_llm("m1", [], sensitive=False, chain=["m1", "m2"], transport=transport, health=RecordingHealth(),
                               sleep=lambda s: None) == "fine"
    assert seen == ["m1", "m2"]


@pytest.mark.parametrize("returned", [ALLOWED.upper(), f"  {ALLOWED}  ", ALLOWED.title()])
def test_the_returned_model_name_is_compared_case_and_whitespace_insensitively(returned):
    # LC05: the proxy may report the same model in another spelling; that must not discard a valid answer
    out = llm_client.call_llm(ALLOWED, [], chain=[ALLOWED], transport=lambda *a: ("text", returned), health=RecordingHealth(), sleep=lambda s: None)
    assert out == "text"


def test_another_model_answering_real_leak_text_is_discarded_and_never_retried():
    calls = []

    def transport(*a):
        calls.append(1)
        return "text", "openai/gpt-oss-20b"
    with pytest.raises(llm_client.ModelMismatchError):
        llm_client.call_llm(ALLOWED, [], chain=[ALLOWED], transport=transport, health=RecordingHealth(), sleep=lambda s: None)
    assert len(calls) == 1
    # synthetic text (sensitive=False) may come from any model
    assert llm_client.call_llm(ALLOWED, [], sensitive=False, chain=[ALLOWED], transport=transport, health=RecordingHealth()) == "text"


# ---------------------------------------------------------------- pinned owner numbers (docs/RUNBOOK_AR.md, D-044, decision 18) ----------
def test_owner_decided_numbers_are_pinned():
    # CF13-CF18: a silent change of a cap is a behaviour change the owner must see
    assert (config.REPLY_MAX_PER_HOUR, config.REPLY_MAX_PER_DAY, config.REPLY_FIRST_HOUR_MAX) == (20, 120, 10)
    assert config.REPLY_DELAY_RANGE == (5, 15) and config.REPLY_PAUSE_EVERY == (8, 12) and config.REPLY_PAUSE_SECONDS == (60, 180)
    assert (config.READ_MAX_PER_HOUR, config.READ_MAX_PER_DAY, config.BACKFILL_HOURLY_RESERVE) == (120, 1500, 30)
    assert (config.LIVE_INTERVAL_SECONDS, config.LIVE_JITTER, config.MONITOR_RESTART_DELAY_MAX) == (1800, 0.20, 300)
    assert (config.PILOT_MAX_LEAKS, config.PILOT_MAX_REQUESTS, config.PILOT_MAX_PAGES) == (3, 25, 1)
    assert config.ENABLE_AUTO_REPLY is False  # OFF until the pilot gate opens


def test_the_geo_thresholds_in_config_and_in_geo_py_cannot_drift_apart():
    # CF19: config.GEO_* is not read by any production code today; until it is removed or wired it must at least agree with geo.py
    assert config.GEO_PALESTINE_MIN_CONFIDENCE == geo.PALESTINE_MIN_CONFIDENCE
    assert config.GEO_ISRAEL_ONLY_MAX_PALESTINE_CONFIDENCE == geo.ISRAEL_ONLY_MAX_PALESTINE
