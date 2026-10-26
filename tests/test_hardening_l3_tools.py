"""Hardening L3 (mutation testing): start-up decisions of the manual entry points, tested with sentinels (no browser, no network, no real site).
`rate_limiter.configure` is the first thing every tool does after its guards, so a sentinel raised there proves "the guards let it through"."""
import types

import pytest

from adapters.darkforums import auth, reply
from core import config, fetch, rate_limiter, site_guard
from tools import run_backfill, run_monitor, run_replies

FORUM = "https://forum.example"


class Reached(Exception):
    """Raised by the fake rate_limiter.configure: the tool got past all its start-up guards."""

    def __init__(self, kwargs):
        super().__init__("configure reached")
        self.kwargs = kwargs


@pytest.fixture
def reached(monkeypatch):
    def configure(data_dir=None, scale=1.0, pilot_cap=None, cap_kind="pilot"):
        raise Reached({"data_dir": data_dir, "scale": scale, "pilot_cap": pilot_cap})
    monkeypatch.setattr(rate_limiter, "configure", configure)
    monkeypatch.setenv("ACCEPT_DELAY_SCALE", "0")


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """An open pilot gate for the host forum.example (the flag is a plain file in a temp dir)."""
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    site_guard.write_signed_flag(tmp_path, "PILOT_GATE_OPEN.flag")
    return tmp_path


def argv(tmp_path, *extra, base=FORUM):
    return ["--start", "--db", str(tmp_path / "t.db"), "--data-dir", str(tmp_path), "--base-url", base, *extra]


TOOLS = [run_monitor, run_backfill, run_replies]


@pytest.mark.parametrize("tool", TOOLS)
def test_a_real_host_without_the_pilot_gate_is_refused_before_anything_starts(tool, tmp_path, reached, monkeypatch):
    # TL07, TL08 (and the same guard in run_backfill)
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    assert tool.main(argv(tmp_path)) == 2


@pytest.mark.parametrize("tool", TOOLS)
def test_the_delay_scale_variable_is_ignored_for_a_real_host(tool, tmp_path, reached, gate):
    # TL01, TL11 and the run_replies twin: tests may shrink the delays on the mock only
    if tool is run_backfill:                      # D-110: the old backfill is FORBIDDEN on the real site, it never reaches the limiter at all
        assert tool.main(argv(gate)) == 2
    else:
        with pytest.raises(Reached) as seen:
            tool.main(argv(gate))
        assert seen.value.kwargs["scale"] == 1.0
    with pytest.raises(Reached) as seen:
        tool.main(argv(gate, base=config.MOCK_BASE_URL))
    assert seen.value.kwargs["scale"] == 0.0


def test_the_monitor_refuses_to_start_while_a_kill_flag_exists(tmp_path, reached):
    # TL06
    (tmp_path / "KILL_LIVE.flag").write_text("x")
    assert run_monitor.main(argv(tmp_path, base=config.MOCK_BASE_URL)) == 2


def test_pilot_start_is_refused_exactly_at_the_leak_and_read_caps(tmp_path, reached, monkeypatch):
    # TL02, TL03
    base = config.MOCK_BASE_URL
    for state, refused in (((config.PILOT_MAX_LEAKS, 0, False), True), ((config.PILOT_MAX_LEAKS - 1, 0, False), False),
                           ((0, config.PILOT_MAX_REQUESTS, False), True), ((0, config.PILOT_MAX_REQUESTS - 1, False), False),
                           ((0, 0, True), True)):
        monkeypatch.setattr(run_monitor, "pilot_state", lambda args, data_dir, s=state: s)
        if refused:
            assert run_monitor.main(argv(tmp_path, "--pilot", base=base)) == 2, state
        else:
            with pytest.raises(Reached):
                run_monitor.main(argv(tmp_path, "--pilot", base=base))


def test_pilot_mode_hands_the_lifetime_cap_to_the_limiter_and_switches_backfill_and_replies_off(tmp_path, reached):
    # TL04, TL05
    args = types.SimpleNamespace()
    captured = {}
    original = run_monitor.cmd_start

    def spy(a):
        captured["args"] = a
        return original(a)
    run_monitor.cmd_start, restore = spy, original
    try:
        with pytest.raises(Reached) as seen:
            run_monitor.main(argv(tmp_path, "--pilot", "--with-backfill", "--with-replies", base=config.MOCK_BASE_URL))
    finally:
        run_monitor.cmd_start = restore
    assert seen.value.kwargs["pilot_cap"] == config.PILOT_MAX_REQUESTS
    assert captured["args"].with_backfill is False and captured["args"].with_replies is False
    with pytest.raises(Reached) as seen:
        run_monitor.main(argv(tmp_path, base=config.MOCK_BASE_URL))
    assert seen.value.kwargs["pilot_cap"] is None


# ---------------------------------------------------------------- reply structure per host class ------------------------------------------
class _Session:
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _record_queue(monkeypatch):
    seen = {}
    monkeypatch.setattr(fetch, "BrowserSession", lambda *a, **k: _Session())
    monkeypatch.setattr(reply, "HttpReplySender", lambda session, sel=None, data_dir=None, monitor=None: types.SimpleNamespace(sel=sel))
    monkeypatch.setattr(reply, "run_reply_queue", lambda conn, sender, **kw: seen.update(kw) or {"revealed": 0})
    return seen


def test_run_replies_uses_the_mock_structure_for_loopback_only(tmp_path, monkeypatch, gate):
    # TL09
    seen = _record_queue(monkeypatch)
    monkeypatch.setattr(auth, "ensure_session", lambda *a, **k: None)
    monkeypatch.setenv("ACCEPT_DELAY_SCALE", "0")
    try:
        assert run_replies.main(argv(gate, base=FORUM)) == 0
        assert not seen["sel"].get("hidden_content_css")  # real host: the (empty) configured structure
        seen.clear()
        assert run_replies.main(argv(gate, base=config.MOCK_BASE_URL)) == 0
        assert seen["sel"]["hidden_content_css"]  # loopback: the mock structure
    finally:
        rate_limiter.configure(None)


def test_monitor_replies_use_the_mock_structure_for_loopback_only_and_at_most_5_per_cycle(tmp_path, monkeypatch):
    # TL10, TL13
    from core import db, leak_analyzer, palestine_pipeline, watchlist
    seen = _record_queue(monkeypatch)
    monkeypatch.setattr(watchlist, "load_entries", lambda conn: [])
    monkeypatch.setattr(leak_analyzer, "run_preliminary", lambda conn, entries, **k: types.SimpleNamespace(analyzed=0))
    monkeypatch.setattr(leak_analyzer, "run_full", lambda *a, **k: None)
    monkeypatch.setattr(palestine_pipeline, "run_pending", lambda *a, **k: None)
    for base, mock in ((FORUM, False), (config.MOCK_BASE_URL, True)):
        args = types.SimpleNamespace(with_replies=True, base_url=base, session_path=str(tmp_path / "s.json"))
        run_monitor.process_new_factory(args, tmp_path)(None, [])
        assert bool(seen["sel"].get("hidden_content_css")) is mock and seen["max_replies"] == 5
