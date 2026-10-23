"""D-066: progressive cooldown after a 429: 30, 60, 120, then 180 s (CAPPED), reset by the first success, persisted across restarts; the chain moves on at once and skips a cooling model."""
import requests

from core import config
from core.llm_client import call_llm
from core.model_health import RATE_LIMIT_STEPS, ModelHealth

P, U = config.LLM_ACTIVE_CHAIN_DEFAULT[:2]


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class R:
    status_code = 429


def e429():
    return requests.HTTPError("HTTP 429", response=R())


def cooldown_after(h, clock):
    h.record_failure(P, "rate_limit")
    import sqlite3
    c = sqlite3.connect(h.db_path)
    until = c.execute("SELECT cooldown_until FROM model_health WHERE model = ?", (P,)).fetchone()[0]
    return until - clock.t


def test_sequence_is_30_60_120_180_and_never_more_than_180(tmp_path):
    clk = Clock()
    h = ModelHealth(tmp_path / "h.db", now=clk)
    got = []
    for _ in range(7):
        got.append(cooldown_after(h, clk))
        clk.t += 1000                                  # the cooldown has passed: the next test call fails with 429 again
    assert got == [30, 60, 120, 180, 180, 180, 180] and RATE_LIMIT_STEPS == (30, 60, 120, 180) and max(got) == 180


def test_first_success_resets_the_sequence(tmp_path):
    clk = Clock()
    h = ModelHealth(tmp_path / "h.db", now=clk)
    cooldown_after(h, clk)
    cooldown_after(h, clk)
    h.record_success(P)
    assert h.is_available(P) and cooldown_after(h, clk) == 30


def test_state_survives_a_restart(tmp_path):
    clk = Clock()
    cooldown_after(ModelHealth(tmp_path / "h.db", now=clk), clk)
    cooldown_after(ModelHealth(tmp_path / "h.db", now=clk), clk)       # a NEW instance (= a restarted process) continues at step 2
    again = ModelHealth(tmp_path / "h.db", now=clk)
    assert not again.is_available(P)
    clk.t += 59
    assert not again.is_available(P)
    clk.t += 2
    assert again.is_available(P)
    assert cooldown_after(again, clk) == 120                                # and the third step follows


def test_during_the_cooldown_the_chain_goes_straight_to_the_next_model_without_calling_the_primary(tmp_path):
    clk = Clock()
    h = ModelHealth(tmp_path / "h.db", now=clk)
    calls = []

    def transport(base, model, msgs, mt, to):
        calls.append(model)
        if model == P:
            raise e429()
        return "ok", model
    assert call_llm(P, [], chain=[P, U], transport=transport, health=h, sleep=lambda s: None).model_used == U
    assert calls == [P, U]                                                    # one 429, no retry on the primary
    calls.clear()
    clk.t += 10                                                               # still inside the 30 s cooldown
    assert call_llm(P, [], chain=[P, U], transport=transport, health=h, sleep=lambda s: None).model_used == U
    assert calls == [U]                                                       # the primary was NOT called
    calls.clear()
    clk.t += 30                                                               # cooldown over: ONE test call, 429 again -> 60 s
    call_llm(P, [], chain=[P, U], transport=transport, health=h, sleep=lambda s: None)
    assert calls == [P, U] and not h.is_available(P)
    clk.t += 59
    assert not h.is_available(P)
