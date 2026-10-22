"""D-060/D-062 on the REAL patched image worker with fake model servers and a TRAP listener (tools/image_agent_e2e3.py, part scripted)."""
import pytest

from core import agent_runner

pytestmark = pytest.mark.skipif(not agent_runner.local_only_installed(), reason="agent patch 3 not applied")


@pytest.fixture(scope="module")
def rep():
    from tools import image_agent_e2e3
    return image_agent_e2e3.part_scripted()


M1, M2, M3 = "MiMo-V2.6-Pro", "GLM-5.3-Flash", "Kimi-K2.6"


def test_refusal_gets_one_preamble_retry_on_the_same_model_then_the_next_models(rep):
    assert rep["02_refusal_then_preamble_same_model_ok"]["vision_calls"] == [(M1, "plain"), (M1, "preamble")]
    assert rep["03_refusal_twice_then_second_model"]["vision_calls"] == [(M1, "plain"), (M1, "preamble"), (M2, "plain")]
    assert rep["04_second_refuses_third_reads"]["vision_calls"][-1] == (M3, "plain") and rep["04_second_refuses_third_reads"]["status"] == "success"
    assert rep["01_good_first_model"]["vision_calls"] == [(M1, "plain")]


def test_all_three_refusing_ends_unreadable_with_the_local_text_kept_never_generic(rep):
    r = rep["05_all_three_refuse_then_tesseract_unreadable"]
    assert [c[0] for c in r["vision_calls"]] == [M1, M1, M2, M2, M3, M3] and r["status"] == "failed" and r["retryable"] == 0
    assert r["class"] is None and r["reason"].startswith("unreadable:") and r["local_text_kept"]


def test_outage_is_retryable_and_hands_over_local_text(rep):
    r = rep["07_all_outage_retryable_with_local_text"]
    assert r["status"] == "failed" and r["retryable"] == 1 and r["local_text_kept"] and r["class"] is None
    assert rep["10_hung_model"]["retryable"] == 1 and rep["06_low_conf_outage_third_ok"]["status"] == "success"


def test_wrong_or_missing_returned_name_fails_closed_and_stops_the_chain(rep):
    assert "model_mismatch" in rep["08_wrong_returned_name_fails_closed"]["reason"] and len(rep["08_wrong_returned_name_fails_closed"]["vision_calls"]) == 3     # M1 x2, M2; M3 never asked
    assert "model_mismatch" in rep["09_empty_returned_name_fails_closed"]["reason"] and len(rep["09_empty_returned_name_fails_closed"]["vision_calls"]) == 1


def test_no_image_bytes_ever_reach_the_text_proxy(rep):
    assert all(v.get("image_bytes_to_text_proxy", 0) == 0 for v in rep.values())


def test_empty_allow_list_runs_local_only_and_the_trap_sees_not_one_connection(rep):
    r = rep["11_empty_allowlist_local_only_trap"]
    assert r["trap_connections"] == 0 and r["fake_server_hits"] == 0
    assert r["rows"][0]["status"] == "success" and r["rows"][0]["analysis_path"] == "local_only" and r["rows"][1]["reason"].startswith("unreadable:local_only")


def test_an_exhausted_image_is_finished_local_only_by_our_layer(rep):
    r = rep["12_exhausted_image_is_finished_or_surfaced"]
    assert r["trace"][-1]["attempts"] == 3 and r["review"]["status"] == "analysed" and "local_only_fallback" in r["review"]["signals"]
    assert r["agent_row_untouched_by_us"] == {"status": "failed", "retryable": 1, "attempts": 3}
