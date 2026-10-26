"""D-107: ANALYSIS-ONLY mode. tools/run_analysis.py --analysis-only analyses the leaks that are already stored with the local text models while BLOCKED.flag exists; it ignores ONLY BLOCKED.flag,
only at the two local-model guard points, refuses any KILL_*.flag, and makes every site path raise. The tests also fail if any network / fetch / browser call is attempted."""
import socket

import pytest

from core import analysis_mode, block_detector, config, db, fetch, leak_analyzer, llm_client, site_guard
from tests.test_hardening_l4 import add_leak, classifier


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A temp data dir that is also config.DATA_DIR (llm_client checks the flags of config.DATA_DIR), a database with two pending leaks, BLOCKED.flag present."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    analysis_mode.disable()
    path = tmp_path / "a.db"
    db.init_db(path)
    conn = db.connect(path)
    add_leak(conn, "t-1", title="Customer list of a shop", body="records")
    add_leak(conn, "t-2", title="Another dump", body="records")
    (tmp_path / "BLOCKED.flag").write_text("source=real\nreason=challenge_or_block_page\ntime=x\n")
    yield tmp_path, conn, path
    analysis_mode.disable()
    conn.close()


def model_call(model, messages, max_tokens=0, **kw):
    """Stands in for call_llm: it goes through the SAME guard call_llm makes before and during every model call, then answers."""
    llm_client._interrupt(True)
    return classifier(0.1)


def forbid_network(monkeypatch):
    attempts = []

    def no(*a, **k):
        attempts.append(a)
        raise AssertionError("a network / fetch / browser call was attempted in analysis-only mode")
    import requests
    monkeypatch.setattr(fetch, "fetch_page", no)
    monkeypatch.setattr(fetch.BrowserSession, "__enter__", no)
    monkeypatch.setattr(fetch, "fetch_image_bytes", no)
    monkeypatch.setattr(requests.sessions.Session, "request", no)
    real_connect = socket.socket.connect

    def guarded(self, address, *a, **k):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            attempts.append(address)
            raise AssertionError(f"connect to {address} in analysis-only mode")
        return real_connect(self, address, *a, **k)
    monkeypatch.setattr(socket.socket, "connect", guarded)
    return attempts


def test_without_the_switch_a_blocked_flag_stops_the_analysis(world):
    tmp, conn, path = world
    with pytest.raises(block_detector.BlockedError):
        leak_analyzer.run_preliminary(conn, [], call=model_call, data_dir=tmp)
    with pytest.raises(block_detector.BlockedError):
        llm_client._interrupt(True)
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis").fetchone()[0] == 0


def test_with_the_switch_the_stored_leaks_are_analysed_while_blocked_flag_exists_and_nothing_touches_the_network(world, monkeypatch):
    tmp, conn, path = world
    attempts = forbid_network(monkeypatch)
    analysis_mode.enable()
    result = leak_analyzer.run_preliminary(conn, [], call=model_call, data_dir=tmp)
    assert result.analyzed == 2 and conn.execute("SELECT COUNT(DISTINCT leak_id) FROM leak_analysis").fetchone()[0] == 2
    assert attempts == [] and (tmp / "BLOCKED.flag").exists()                          # the flag is untouched


def test_a_kill_flag_still_stops_it_and_so_does_a_kill_flag_appearing_between_leaks(world):
    tmp, conn, path = world
    analysis_mode.enable()
    (tmp / "KILL_ALL.flag").write_text("x")
    with pytest.raises(block_detector.KillFlagError):
        leak_analyzer.run_preliminary(conn, [], call=model_call, data_dir=tmp)
    with pytest.raises(block_detector.KillFlagError):
        llm_client._interrupt(True)
    (tmp / "KILL_ALL.flag").unlink()
    seen = []

    def kill_after_first(model, messages, max_tokens=0, **kw):
        seen.append(1)
        out = model_call(model, messages, max_tokens)
        if len(seen) == 1:
            (tmp / "KILL_NOW.flag").write_text("x")                                    # appears after the first leak was answered
        return out
    with pytest.raises(block_detector.KillFlagError):
        leak_analyzer.run_preliminary(conn, [], call=kill_after_first, data_dir=tmp)
    assert conn.execute("SELECT COUNT(DISTINCT leak_id) FROM leak_analysis").fetchone()[0] == 1


def test_every_other_guard_still_refuses_blocked_flag_in_analysis_only_mode(world):
    tmp, conn, path = world
    analysis_mode.enable()
    for guard in (block_detector.guard_all_flags, block_detector.guard_startup):
        with pytest.raises(block_detector.BlockedError):
            guard(tmp)
    with pytest.raises(block_detector.BlockedError):
        block_detector.BlockMonitor(data_dir=tmp).check({"status": 200, "url": "u", "final_url": "u", "html": "<html></html>", "logged_in": True})


def test_every_site_path_refuses_in_analysis_only_mode_even_for_the_mock(world):
    tmp, conn, path = world
    (tmp / "BLOCKED.flag").unlink()                                                    # so a refusal below can only come from analysis-only mode
    analysis_mode.enable()
    for call in (lambda: fetch.fetch_page("http://127.0.0.1:9/x", data_dir=tmp), lambda: fetch.fetch_page("https://forum.example/x", data_dir=tmp),
                 lambda: fetch.fetch_image_bytes("https://forum.example/i.png", data_dir=tmp),
                 lambda: fetch._post_with_hops(None, "https://forum.example/p", {}, tmp, False, False, False),
                 lambda: fetch.BrowserSession(str(tmp / "s.json")).__enter__(),
                 lambda: site_guard.check_url_allowed("https://forum.example/x", "GET", data_dir=tmp)):
        with pytest.raises(analysis_mode.AnalysisOnlyRefused):
            call()
    analysis_mode.disable()
    with pytest.raises(Exception) as exc:                                              # and it is the mode that refused, not something else: without it the same call is a different error
        site_guard.check_url_allowed("https://forum.example/x", "GET", data_dir=tmp)
    assert not isinstance(exc.value, analysis_mode.AnalysisOnlyRefused)


def test_the_cli_flag_runs_the_analysis_on_a_blocked_folder_and_the_default_refuses(world, monkeypatch, capsys):
    from tools import run_analysis
    tmp, conn, path = world
    conn.close()
    monkeypatch.setattr(llm_client, "call_llm", lambda model, messages, max_tokens=0, **kw: model_call(model, messages, max_tokens))
    attempts = forbid_network(monkeypatch)
    assert run_analysis.main(["--db", str(path)]) == 2
    assert "use --analysis-only" in capsys.readouterr().out
    assert run_analysis.main(["--db", str(path), "--analysis-only"]) == 0
    out = capsys.readouterr().out
    assert "ANALYSIS-ONLY" in out and "analyzed=2" in out and attempts == []


def test_analysis_only_sends_no_discord_message_even_for_a_palestinian_critical_label(world, monkeypatch):
    """Audit M2: leak_analyzer -> palestine_pipeline -> palestine_notify -> discord_notify -> requests.post must not happen in this mode (BLOCKED.flag is when the owner expects silence)."""
    from core import discord_notify
    tmp, conn, path = world
    attempts = forbid_network(monkeypatch)
    analysis_mode.enable()
    assert discord_notify.send_alert_status("hello", webhook_url="https://discord.example/webhook")[0] is False
    assert discord_notify.send_alert("hello") is False
    palestinian = lambda model, messages, max_tokens=0, **kw: (llm_client._interrupt(True), classifier(0.97, 9))[1]       # noqa: E731
    leak_analyzer.run_preliminary(conn, [], call=palestinian, data_dir=tmp)
    assert attempts == []
    analysis_mode.disable()
    sent = []
    assert discord_notify.send_alert_status("hello", sender=lambda url, text: sent.append(text) or 204, webhook_url="https://discord.example/webhook") == (True, "HTTP 204") and sent == ["hello"]
