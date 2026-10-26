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


# ---------------------------------------------------------------- D-109: a Palestine-positive result in analysis-only mode: alert row + urgent list yes, Discord push deferred and re-sent later
def palestinian(model, messages, max_tokens=0, **kw):
    llm_client._interrupt(True)
    return classifier(0.97, 9)


def test_a_palestinian_result_in_analysis_only_mode_still_writes_the_alert_and_the_urgent_entry_and_defers_only_the_push(world, monkeypatch):
    from core import palestine_notify
    tmp, conn, path = world
    attempts = forbid_network(monkeypatch)
    sent = []
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda msg: sent.append(msg) or True)
    analysis_mode.enable()
    leak_analyzer.run_preliminary(conn, [], call=palestinian, data_dir=tmp)
    alerts = conn.execute("SELECT alert_type, severity FROM alerts ORDER BY leak_id").fetchall()
    assert len(alerts) == 2 and all(tuple(a) == ("palestine_leak", "critical") for a in alerts)           # the dashboard's Alerts page has them
    assert conn.execute("SELECT COUNT(*) FROM urgent_leaks").fetchone()[0] == 2                         # and the Urgent list (view over the latest analysis)
    assert palestine_notify.pending_ids(conn) == [1, 2] and sent == [] and attempts == []              # only the push is deferred; nothing was sent, no network
    # the missed push, once the flag is cleared and analysis-only mode is off
    analysis_mode.disable()
    assert palestine_notify.renotify_pending(conn, data_dir=tmp) == [] and sent == []                 # BLOCKED.flag still there: no push (audit L7)
    (tmp / "BLOCKED.flag").unlink()
    assert palestine_notify.renotify_pending(conn, data_dir=tmp, apply=False) == [(1, "would_send"), (2, "would_send")] and sent == []      # dry run
    assert palestine_notify.renotify_pending(conn, data_dir=tmp) == [(1, "sent"), (2, "sent")] and len(sent) == 2
    assert palestine_notify.pending_ids(conn) == [] and palestine_notify.renotify_pending(conn, data_dir=tmp) == [] and len(sent) == 2       # once only
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE alert_type = 'palestine_leak'").fetchone()[0] == 2        # no duplicate alert rows


def test_renotify_does_nothing_while_analysis_only_is_on_and_waits_when_the_limit_is_used_up(world, monkeypatch):
    from core import checkpoints, palestine_notify
    tmp, conn, path = world
    sent = []
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda msg: sent.append(msg) or True)
    analysis_mode.enable()
    leak_analyzer.run_preliminary(conn, [], call=palestinian, data_dir=tmp)
    assert palestine_notify.renotify_pending(conn, data_dir=tmp) == [] and sent == []              # still on: nothing goes out
    analysis_mode.disable()
    (tmp / "BLOCKED.flag").unlink()
    monkeypatch.setattr(config, "DISCORD_PALESTINE_MAX_PER_HOUR", 1)
    out = palestine_notify.renotify_pending(conn, data_dir=tmp)
    assert [r for _, r in out] == ["sent", "deferred_cap"] and len(sent) == 1                      # the usual limit applies; the second WAITS (D-110), it is not dropped
    assert palestine_notify.pending_ids(conn) == [2] and int(checkpoints.get(conn, "discord_palestine_suppressed", 0) or 0) == 0


def test_the_renotify_tool_refuses_while_blocked_and_sends_after(world, monkeypatch, capsys):
    from core import palestine_notify
    from tools import renotify_pending
    tmp, conn, path = world
    sent = []
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda msg: sent.append(msg) or True)
    analysis_mode.enable()
    leak_analyzer.run_preliminary(conn, [], call=palestinian, data_dir=tmp)
    analysis_mode.disable()
    conn.close()
    assert renotify_pending.main(["--db", str(path), "--apply"]) == 2 and sent == []              # BLOCKED.flag is still there
    assert "REFUSED" in capsys.readouterr().out
    (tmp / "BLOCKED.flag").unlink()
    assert renotify_pending.main(["--db", str(path)]) == 0 and sent == []                          # dry run lists
    assert "would_send" in capsys.readouterr().out
    assert renotify_pending.main(["--db", str(path), "--apply"]) == 0 and len(sent) == 2


def test_the_monitor_cycle_re_sends_deferred_pushes_before_its_normal_work(world, monkeypatch):
    import argparse
    from core import palestine_notify, palestine_pipeline
    from tools import run_monitor
    tmp, conn, path = world
    sent = []
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda msg: sent.append(msg) or True)
    analysis_mode.enable()
    leak_analyzer.run_preliminary(conn, [], call=palestinian, data_dir=tmp)
    analysis_mode.disable()
    (tmp / "BLOCKED.flag").unlink()
    monkeypatch.setattr(leak_analyzer, "run_preliminary", lambda *a, **k: type("R", (), {"analyzed": 0})())
    monkeypatch.setattr(palestine_pipeline, "run_pending", lambda *a, **k: {})
    run_monitor.process_new_factory(argparse.Namespace(with_replies=False), tmp)(conn, [])
    assert len(sent) == 2
