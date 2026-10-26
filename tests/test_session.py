"""D-083: supervised sessions. The session gate is separate from the pilot gate (PILOT_DONE.flag is never touched); every limit is enforced in code; the runner never opens a gate;
it closes the session in every exit path. Mock forum + temp data dirs only: no real site, no proxy, no model."""
import json
import os
import random
import sqlite3
import time
import subprocess
import sys

import pytest
import requests

from core import config, db, request_budget, scheduler, site_guard
from core.live_monitor import MonitorStop, SessionTimeUp
from tools import run_session


# ------------------------------------------------------------------ the session gate (site_guard)
@pytest.fixture
def d(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example.invalid")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)       # D-086: a test process is not a session unless it says so
    return tmp_path


def open_session(d, sid="s1"):
    return site_guard.write_signed_flag(d, site_guard.SESSION_GATE_FLAG, {"session_id": sid})


def test_a_signed_session_gate_opens_the_forum_host_even_with_PILOT_DONE_present(d):
    (d / site_guard.DONE_FLAG).write_text('{"reason": "pilot"}')
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed("https://forum.example.invalid/x", "GET", data_dir=d)
    open_session(d)
    assert site_guard.session_flag_open(d) and not site_guard.gate_open(d)              # the owner's permission exists, but THIS process is not that session
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed("https://forum.example.invalid/x", "GET", data_dir=d)
    site_guard.activate_session("s1")
    assert site_guard.gate_open(d) and site_guard.session_info(d)["session_id"] == "s1"
    site_guard.check_url_allowed("https://forum.example.invalid/x", "GET", data_dir=d)
    with pytest.raises(site_guard.RealSiteRefused):                                              # still only the forum host, and still no writes from a read
        site_guard.check_url_allowed("https://evil.example/x", "GET", data_dir=d)
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed("https://forum.example.invalid/x", "POST", data_dir=d)
    assert (d / site_guard.DONE_FLAG).exists()                                                   # PILOT_DONE.flag untouched by opening


def test_a_hand_made_or_foreign_session_flag_opens_nothing(d, tmp_path_factory):
    (d / site_guard.SESSION_GATE_FLAG).write_text(json.dumps({"name": site_guard.SESSION_GATE_FLAG, "info": {"session_id": "x"}, "mac": "0" * 64, "nonce": "n", "opened_at": "2026-10-24T00:00:00Z"}))
    assert not site_guard.gate_open(d) and site_guard.session_info(d) is None
    other = tmp_path_factory.mktemp("other")
    open_session(other)
    (d / site_guard.SESSION_GATE_FLAG).write_bytes((other / site_guard.SESSION_GATE_FLAG).read_bytes())    # a valid flag of ANOTHER data dir
    assert not site_guard.gate_open(d)


def test_the_session_gate_expires_after_6_hours(d, monkeypatch):
    open_session(d)
    site_guard.activate_session("s1")
    real = site_guard.flag_age_seconds
    monkeypatch.setattr(site_guard, "flag_age_seconds", lambda data_dir, name, now=None: config.PILOT_GATE_TTL_S + 5)
    assert not site_guard.gate_open(d)
    monkeypatch.setattr(site_guard, "flag_age_seconds", real)
    assert site_guard.gate_open(d)


def test_close_session_closes_only_that_session_and_never_touches_PILOT_DONE(d):
    (d / site_guard.DONE_FLAG).write_text('{"reason": "pilot"}')
    before = (d / site_guard.DONE_FLAG).read_text()
    open_session(d, "s1")
    site_guard.write_signed_flag(d, site_guard.REPLY_ON_FLAG, {})
    site_guard.activate_session("s1")
    assert site_guard.gate_open(d)
    site_guard.close_session(d, "owner stop", "s1", {"leaks": 2})
    assert not site_guard.gate_open(d) and not (d / site_guard.SESSION_GATE_FLAG).exists() and not (d / site_guard.REPLY_ON_FLAG).exists()
    done = json.loads((d / site_guard.SESSION_DONE_FLAG).read_text())
    assert done["session_id"] == "s1" and done["summary"] == {"leaks": 2} and (d / site_guard.DONE_FLAG).read_text() == before
    site_guard.close_session(d, "again", "s1")                                                   # idempotent
    open_session(d, "s2")                                                                        # a NEW session is not closed by the old SESSION_DONE.flag
    site_guard.activate_session("s2")
    assert site_guard.gate_open(d) and site_guard.session_closed(d, "s1") and not site_guard.session_closed(d, "s2")


# ------------------------------------------------------------------ open_pilot_gate.py --session
def test_open_pilot_gate_session_opens_only_the_session_gate_and_leaves_PILOT_DONE(d, monkeypatch):
    from tools import open_pilot_gate
    (d / site_guard.DONE_FLAG).write_text('{"reason": "pilot"}')
    ok = lambda *a, **k: (True, "stubbed")      # noqa: E731
    monkeypatch.setattr(open_pilot_gate, "check_tags", ok)
    monkeypatch.setattr(open_pilot_gate, "check_acceptance", ok)
    monkeypatch.setattr(open_pilot_gate, "check_site_lock", ok)
    monkeypatch.setattr(open_pilot_gate, "check_real_url", lambda: (True, "set"))
    monkeypatch.setattr(open_pilot_gate, "check_env_clean", lambda: (True, "clean"))
    runner = lambda cmd, **k: type("R", (), {"stdout": "abc\n", "returncode": 0})()      # noqa: E731
    assert open_pilot_gate.main(["--data-dir", str(d), "--session"], runner=runner) == 0         # dry run
    assert not (d / site_guard.SESSION_GATE_FLAG).exists()
    assert open_pilot_gate.main(["--data-dir", str(d), "--session", "--with-reply", "--open"], runner=runner) == 2
    assert open_pilot_gate.main(["--data-dir", str(d), "--session", "--open"], runner=runner) == 0
    assert site_guard.session_flag_open(d) and not (d / site_guard.GATE_FLAG).exists() and not (d / site_guard.REPLY_ON_FLAG).exists()
    assert (d / site_guard.DONE_FLAG).exists()
    assert open_pilot_gate.main(["--data-dir", str(d), "--open"], runner=runner) == 1            # the PILOT gate still refuses because of PILOT_DONE.flag
    assert open_pilot_gate.main(["--data-dir", str(d), "--session", "--close"], runner=runner) == 0
    assert not site_guard.gate_open(d)


# ------------------------------------------------------------------ run_session refusals
def args_for(d, *extra, real=False):
    ns = run_session.argparse.Namespace(session_path=None, rehearsal=not real, minutes=60, leaks=10, reads=60, pages=1, data_dir=str(d), db=str(d / "x.db"),
                                        base_url=config.SITE_BASE_URL if not real else "https://forum.example.invalid")
    for k, v in extra:
        setattr(ns, k, v)
    return ns


def test_limits_are_enforced_against_the_owner_ceilings(d):
    for key in ("minutes", "leaks", "reads", "pages"):
        for bad in (0, config.SESSION_CEILINGS[key] + 1):
            out = run_session.refusals(args_for(d, (key, bad)), d, "s1")
            assert any(f"--{key} must be between 1 and {config.SESSION_CEILINGS[key]}" in r for r in out), (key, bad)
    assert config.SESSION_DEFAULTS == {"minutes": 60, "leaks": 10, "reads": 60, "pages": 1}
    assert run_session.refusals(args_for(d), d, "s1") == []


def test_real_mode_refuses_without_gate_without_ledger_with_reply_switch_or_a_flag(d, monkeypatch):
    monkeypatch.setattr(run_session.preflight_window, "run_checks", lambda *a, **k: [])
    out = run_session.refusals(args_for(d, real=True), d, "none")
    assert any("no open session gate" in r for r in out) and any("real-site ledger missing" in r for r in out)
    open_session(d)
    site_guard.ledger_append(d, {"event": "request", "id": "h", "historical": True, "host": "forum.example.invalid", "ts": "2026-10-17T16:38:00Z"})
    assert run_session.refusals(args_for(d, real=True), d, "s1") == []
    site_guard.write_signed_flag(d, site_guard.REPLY_ON_FLAG, {})
    assert any("never replies" in r for r in run_session.refusals(args_for(d, real=True), d, "s1"))
    site_guard.close_session(d, "x", "s1")
    open_session(d, "s1")                                                                         # the same id again after it ended
    assert any("already ended" in r for r in run_session.refusals(args_for(d, real=True), d, "s1"))
    (d / site_guard.REPLY_ON_FLAG).unlink(missing_ok=True)
    request_budget.bump_total(d, "session:s9")
    open_session(d, "s9")
    assert any("already used reads" in r for r in run_session.refusals(args_for(d, real=True), d, "s9"))
    (d / "KILL_LIVE.flag").write_text("x")
    assert any("stop flag present" in r for r in run_session.refusals(args_for(d, real=True), d, "s9"))


def test_a_real_run_never_opens_the_gate_itself(d, monkeypatch, capsys):
    monkeypatch.setattr(run_session.preflight_window, "run_checks", lambda *a, **k: [])
    site_guard.ledger_append(d, {"event": "request", "id": "h", "historical": True, "host": "forum.example.invalid", "ts": "2026-10-17T16:38:00Z"})
    called = []
    code = run_session.main(["--data-dir", str(d), "--db", str(d / "x.db"), "--base-url", "https://forum.example.invalid"], runner=lambda *a, **k: called.append(1))
    assert code == 2 and called == [] and "SESSION REFUSED" in capsys.readouterr().out
    assert not (d / site_guard.SESSION_GATE_FLAG).exists() and not (d / site_guard.GATE_FLAG).exists()


def test_every_exit_path_closes_the_session_and_prints_the_arabic_summary(d, capsys):
    def boom(*a, **k):
        raise RuntimeError("runner exploded")
    code = run_session.main(["--rehearsal", "--data-dir", str(d), "--db", str(d / "x.db"), "--no-analysis"], runner=boom)
    out = capsys.readouterr().out
    done = json.loads((d / site_guard.SESSION_DONE_FLAG).read_text())
    assert code == 1 and done["session_id"].startswith("rehearsal") and "runner failed: RuntimeError" in done["reason"]
    assert "الجلسة:" in out and "قراءات document: 0/60" in out and "النهاية مش طبيعية: runner failed: RuntimeError" in out and "PILOT_DONE.flag ما انلمس" in out


def test_ledger_breakdown_can_be_limited_to_one_session(d):
    for phase, kind in (("live", "document"), ("session:a", "document"), ("session:a", "script"), ("session:b", "script")):
        site_guard.ledger_append(d, {"event": "request", "id": phase + kind, "phase": phase, "resource_type": kind, "host": "h", "historical": False, "ts": "2026-10-24T00:00:00Z"})
    site_guard.ledger_append(d, {"event": "tripwire", "phase": "session:a", "kind": "per_document"})
    b = site_guard.ledger_breakdown(d, phase="session:a")
    assert (b["documents"], b["subresources"], b["tripwires"]) == (1, 1, 1) and site_guard.ledger_breakdown(d)["documents"] == 2


# ------------------------------------------------------------------ the time limit (scheduler, fake clock)
class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s


@pytest.fixture
def mon_env(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    conn = db.connect(path)
    yield conn, tmp_path
    conn.close()


def make(tmp, conn, cycle, clock, deadline):
    alerts = []
    return scheduler.Monitor(tmp, conn, cycle, clock=clock.time, sleep=clock.sleep, notify=alerts.append, rng=random.Random(3), interval=1800, first_delay_max=0, deadline=deadline), alerts


def test_the_deadline_ends_the_waiting_cleanly_without_an_alert(mon_env):
    conn, tmp = mon_env
    clock = Clock()
    mon, alerts = make(tmp, conn, lambda guard: {}, clock, deadline=clock.now + 3600)
    reason = mon.run()
    assert reason == "stopped: session time limit reached" and alerts == []
    assert 3600 <= clock.now - 1_000_000.0 < 3600 + 2 * scheduler.STEP_SECONDS + 1800      # it did not wait longer than the deadline plus one wait step
    assert not (tmp / scheduler.PID_NAME).exists()


def test_the_deadline_cuts_a_cycle_in_progress_at_the_next_guard(mon_env):
    conn, tmp = mon_env
    clock = Clock()
    seen = []

    def cycle(guard):
        guard()
        clock.now += 4000                                  # a long cycle
        seen.append(1)
        guard()                                            # the next request / model call
        seen.append(2)
    mon, alerts = make(tmp, conn, cycle, clock, deadline=clock.now + 3600)
    assert mon.run() == "stopped: session time limit reached" and seen == [1] and alerts == []


def test_SessionTimeUp_is_a_stop_so_the_running_analysis_is_cut_and_its_leak_stays_queued():
    assert issubclass(SessionTimeUp, MonitorStop)
    from core import leak_analyzer
    assert MonitorStop in leak_analyzer._STOP


# ------------------------------------------------------------------ run_monitor --session on the mock
def run_monitor(tmp, *flags, timeout=180):
    env = dict(os.environ, ACCEPT_DELAY_SCALE="0", SESSION_STORAGE_PATH=str(tmp / "s.json"), SITE_USERNAME="mockuser", SITE_PASSWORD="mock-credential-1")
    return subprocess.run([sys.executable, "tools/run_monitor.py", "--db", str(tmp / "mon.db"), "--data-dir", str(tmp), "--session-path", str(tmp / "s.json"), "--interval", "1",
                           "--first-delay-max", "0", "--no-analysis", *flags], cwd=config.ROOT, env=env, capture_output=True, text=True, timeout=timeout)


def count(tmp, sql):
    c = sqlite3.connect(tmp / "mon.db")
    try:
        return c.execute(sql).fetchone()[0]
    finally:
        c.close()


def test_run_monitor_refuses_values_over_the_ceilings(tmp_path):
    for flag, bad in (("--session-max-leaks", 999), ("--session-max-reads", 0), ("--session-max-minutes", 241), ("--session-max-pages", 4)):
        out = run_monitor(tmp_path, "--start", "--session", "sx", flag, str(bad))
        assert out.returncode == 2 and "REFUSED" in out.stdout and "ceiling" in out.stdout, (flag, out.stdout)
    assert run_monitor(tmp_path, "--start", "--session", "sx", "--pilot").returncode == 2


def test_a_finished_or_timed_out_session_cannot_be_restarted(tmp_path):
    db.init_db(tmp_path / "mon.db")
    conn = db.connect(tmp_path / "mon.db")
    from core import checkpoints
    checkpoints.set(conn, "session_baseline:old", 0)
    checkpoints.set(conn, "session_started:old", "1000")                     # started in 1970: its 60 minutes are long over
    conn.close()
    out = run_monitor(tmp_path, "--start", "--session", "old")
    assert out.returncode == 2 and "is finished" in out.stdout


@pytest.fixture
def mock_one_page(mock):
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "offset": 0, "total_pages": 1}, timeout=5)
    yield mock
    requests.post(mock.base_url + "/__mock/control", json={"offset": 0, "mode": "normal", "total_pages": 3}, timeout=5)


def rehearse(tmp, *flags):
    env = {"ACCEPT_DELAY_SCALE": "0", "SESSION_STORAGE_PATH": str(tmp / "s.json"), "SITE_USERNAME": "mockuser", "SITE_PASSWORD": "mock-credential-1"}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        if not (tmp / "s.json").exists():          # a supervised session never logs in by itself (--allow-relogin 0): the saved session must exist, as it does for the owner
            from adapters.darkforums import auth
            from core import rate_limiter
            rate_limiter.configure(tmp, scale=0.0)
            auth.login(str(tmp / "s.json"), data_dir=tmp, notify=lambda m: None)
            rate_limiter.configure(None)
        return run_session.main(["--rehearsal", "--data-dir", str(tmp), "--db", str(tmp / "mon.db"), "--no-analysis", "--interval", "1", "--first-delay-max", "0",
                                 "--session-path", str(tmp / "s.json"), *flags])
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_the_leak_cap_ends_the_session_and_closes_it(tmp_path, mock_one_page, capsys):
    code = rehearse(tmp_path, "--leaks", "3")
    out = capsys.readouterr().out
    assert code == 0 and "تسريبات انقرأت: 3/3" in out and "session complete: 3 leaks stored" in out
    assert count(tmp_path, "SELECT COUNT(*) FROM leaks") == 3 and count(tmp_path, "SELECT COUNT(*) FROM raw_leaks WHERE scrape_run_id IS NOT NULL") == 3
    done = json.loads((tmp_path / site_guard.SESSION_DONE_FLAG).read_text())
    assert done["summary"]["leaks"] == 3 and not (tmp_path / site_guard.DONE_FLAG).exists() and request_budget.total_used(tmp_path, "pilot") == 0     # the pilot counter is never used
    assert request_budget.total_used(tmp_path, f"session:{done['session_id']}") >= 1


def test_the_document_read_cap_ends_the_session_and_is_counted_apart_from_the_pilot(tmp_path, mock_one_page, capsys):
    code = rehearse(tmp_path, "--reads", "3", "--leaks", "10")
    out = capsys.readouterr().out
    done = json.loads((tmp_path / site_guard.SESSION_DONE_FLAG).read_text())
    assert code == 0 and "قراءات document: 3/3" in out
    assert request_budget.total_used(tmp_path, f"session:{done['session_id']}") == 3 and request_budget.total_used(tmp_path, "pilot") == 0
    assert count(tmp_path, "SELECT COUNT(*) FROM leaks") < 10                          # the cap, not the leak limit, stopped it


# ---- audit H1: the session must be declared before the first guard check, or a real-host session could never start
def test_run_monitor_session_on_a_real_host_passes_the_first_guard_with_an_open_session_gate(d, monkeypatch, capsys):
    from tools import run_monitor
    site_guard.ledger_append(d, {"event": "request", "id": "h", "historical": True, "host": "forum.example.invalid", "ts": "2026-10-17T16:38:00Z"})
    site_guard.write_signed_flag(d, site_guard.SESSION_GATE_FLAG, {"session_id": "s1", "allow_relogin": 0})
    ran = {}

    class Stub:
        def __init__(self, *a, deadline=None, **k):
            ran["deadline"] = deadline

        def install_signal_handlers(self):
            pass

        def run(self, max_cycles=None):
            ran["active"] = site_guard.active_session()
            return "finished: stub"
    monkeypatch.setattr(run_monitor.scheduler, "Monitor", Stub)
    from core import session_launch                                                           # D-102: a real --session needs the record run_session.py writes
    monkeypatch.setenv(session_launch.ENV_NAME, session_launch.write(d, "s1"))
    monkeypatch.setattr(session_launch.os, "getppid", os.getpid)                              # the test plays the wrapper and the monitor at once
    code = run_monitor.main(["--start", "--session", "s1", "--db", str(d / "m.db"), "--data-dir", str(d), "--base-url", "https://forum.example.invalid"])
    out = capsys.readouterr().out
    assert code == 0 and "REFUSED" not in out and ran["active"] == "s1" and ran["deadline"] is not None
    wrong = run_monitor.main(["--start", "--session", "s2", "--db", str(d / "m.db"), "--data-dir", str(d), "--base-url", "https://forum.example.invalid"])
    assert wrong == 2


def test_the_heartbeat_is_refreshed_by_guard_during_a_long_cycle(mon_env):
    conn, tmp = mon_env
    clock = Clock()
    mon, alerts = make(tmp, conn, lambda g: {}, clock, deadline=None)
    mon.guard()
    first = float(mon._get("monitor_heartbeat"))
    clock.now += 2
    mon.guard()
    assert float(mon._get("monitor_heartbeat")) == first                    # rate limited: not on every request
    clock.now += 600
    mon.guard()
    assert float(mon._get("monitor_heartbeat")) == first + 602              # a cycle that runs for minutes still shows life


# ---- D-089: preflight --session refuses a missing / unusable saved session
def write_state(path, cookies):
    path.write_text(json.dumps({"cookies": cookies, "origins": []}))


def ck(name, expires=-1):
    return {"name": name, "value": "SECRET-VALUE-NEVER-PRINTED", "domain": ".x", "path": "/", "expires": expires, "httpOnly": True, "secure": True, "sameSite": "Lax"}


def test_preflight_session_refuses_a_missing_or_unusable_saved_session(tmp_path, capsys):
    from tools import preflight_window as pw
    missing = tmp_path / "none.json"
    level, text = pw.check_saved_session(missing)
    assert level == "FAIL" and "no saved session file" in text and "scripts/login_manual.py" in text and "--allow-relogin 1" in text
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert pw.check_saved_session(bad)[0] == "FAIL" and "corrupt" in pw.check_saved_session(bad)[1]
    nologin = tmp_path / "nologin.json"
    write_state(nologin, [ck("mybb[lastvisit]", time.time() + 1e6)])
    assert pw.check_saved_session(nologin)[0] == "FAIL" and "no persistent login cookie" in pw.check_saved_session(nologin)[1]
    expired = tmp_path / "expired.json"
    write_state(expired, [ck("mybbuser", time.time() - 10)])
    assert pw.check_saved_session(expired)[0] == "FAIL" and "expired" in pw.check_saved_session(expired)[1]
    guest = tmp_path / "guest.json"                                                   # audit M3: an expired remember-me cookie + a guest session cookie is NOT a login
    write_state(guest, [ck("mybbuser", time.time() - 10), ck("sid")])
    assert pw.check_saved_session(guest)[0] == "FAIL" and "expired" in pw.check_saved_session(guest)[1]
    onlysid = tmp_path / "onlysid.json"
    write_state(onlysid, [ck("sid")])
    assert pw.check_saved_session(onlysid)[0] == "FAIL" and "no persistent login cookie" in pw.check_saved_session(onlysid)[1]
    odd = tmp_path / "odd.json"                                                       # audit M4: odd shapes never crash
    for body in ('{"cookies": ["x"]}', '{"cookies": "x"}', '[1, 2]', '{"cookies": [null, 3, {"name": "mybbuser", "expires": "soon"}]}'):
        odd.write_text(body)
        assert pw.check_saved_session(odd)[0] == "FAIL"
    good = tmp_path / "good.json"
    write_state(good, [ck("mybbuser", time.time() + 1e6), ck("sid")])
    level, text = pw.check_saved_session(good)
    assert level == "OK" and "server's answer is known only at the first request" in text and "SECRET-VALUE" not in text


def test_the_owners_allow_relogin_turns_the_refusal_into_a_warning(tmp_path):
    from tools import preflight_window as pw
    level, text = pw.check_saved_session(tmp_path / "none.json", {"session_id": "s", "allow_relogin": 1})
    assert level == "WARN" and "may log in once" in text


def test_the_preflight_command_and_run_session_stop_on_it(d, monkeypatch, capsys):
    from tools import preflight_window as pw
    results = pw.run_checks(str(d / "x.db"), str(d), session=True, session_path=str(d / "none.json"))
    assert ("FAIL", next(t for lv, t in results if lv == "FAIL" and "no saved session file" in t)) in results
    monkeypatch.setattr(run_session.preflight_window, "run_checks", pw.run_checks)
    site_guard.ledger_append(d, {"event": "request", "id": "h", "historical": True, "host": "forum.example.invalid", "ts": "2026-10-17T16:38:00Z"})
    open_session(d)
    out = run_session.refusals(args_for(d, ("session_path", str(d / "none.json")), real=True), d, "s1")
    assert any("preflight:" in r and "no saved session file" in r for r in out)


# ---- owner order 2026-10-25: pre-run plan for --watch, --plan, typed confirmation
def _args(*flags):
    import argparse
    ns = argparse.Namespace(minutes=90, leaks=5, reads=40, pages=1, watch=True, interval=None, first_delay_max=None, yes=False, plan=False, allow_relogin=0)
    for f in flags:
        k, v = f.split("=")
        setattr(ns, k, type(getattr(ns, k))(v) if not isinstance(getattr(ns, k), bool) else v == "True")
    return ns


def test_plan_text_states_minutes_cycles_caps_reads_and_relogin_for_90_minutes():
    text = run_session.plan_text(_args(), "s1", 0)
    assert run_session.cycle_range(_args()) == (3, 4)
    for part in ("up to 90 min", "cycles expected: 3 to 4", "leak cap: 5", "read cap: 40", "expected reads with NO new thread: 6 to 8", "re-login allowed: 0", "replies: locked", "tid guard: ON", "fetches NO thread"):
        assert part in text
    assert "NOT a measurement" not in text and "nothing has been requested" in text


def test_plan_text_changes_with_the_numbers():
    text = run_session.plan_text(_args("minutes=60", "leaks=10", "reads=60", "pages=2"), "s2", 1)
    assert run_session.cycle_range(_args("minutes=60")) == (2, 3)
    assert "leak cap: 10" in text and "read cap: 60" in text and "re-login allowed: 1" in text and "reads per cycle without new threads: 3" in text


def test_confirmation_needs_yes_flag_or_a_typed_yes_and_no_terminal_means_no():
    assert run_session.confirmed(_args("yes=True")) is True
    assert run_session.confirmed(_args(), input_fn=lambda _: "yes", isatty=True) is True
    assert run_session.confirmed(_args(), input_fn=lambda _: "y", isatty=True) is False
    assert run_session.confirmed(_args(), input_fn=lambda _: "yes", isatty=False) is False


def test_plan_flag_prints_and_exits_without_running_anything(tmp_path, capsys):
    def never(*a, **k):
        raise AssertionError("the monitor must not start with --plan")
    code = run_session.main(["--rehearsal", "--watch", "--plan", "--data-dir", str(tmp_path), "--db", str(tmp_path / "x.db"), "--minutes", "90", "--leaks", "5", "--reads", "40"], runner=never)
    out = capsys.readouterr().out
    assert "WATCH PLAN" in out and "cycles expected: 3 to 4" in out and code in (0, 2)
    assert not list(tmp_path.glob("*.flag")) and not (tmp_path / "logs").exists()


def test_real_watch_without_confirmation_stops_before_any_request(tmp_path, capsys, monkeypatch):
    from core import site_guard
    monkeypatch.setattr(site_guard, "real_host", lambda *a, **k: "x")
    monkeypatch.setattr(site_guard, "session_info", lambda d: {"session_id": "s1", "allow_relogin": 0})
    monkeypatch.setattr(run_session, "refusals", lambda *a, **k: [])
    monkeypatch.setenv("SITE_REAL_BASE_URL", "https://real.example/")
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(""))           # not a terminal

    def never(*a, **k):
        raise AssertionError("the monitor must not start without the confirmation")
    code = run_session.main(["--watch", "--data-dir", str(tmp_path), "--db", str(tmp_path / "x.db")], runner=never)
    out = capsys.readouterr().out
    assert code == 2 and "WATCH PLAN" in out and "NOT CONFIRMED" in out


def test_cycle_range_survives_a_zero_interval_and_the_jitter_widens_the_upper_bound():
    zero = _args()
    zero.interval = 0
    assert run_session.cycle_range(zero)[0] >= 1
    assert run_session.cycle_range(_args())[1] == 4 > 90 * 60 // 1800            # the -20% jitter allows a 4th cycle (3 without it)


def test_ctrl_c_at_the_prompt_is_a_no():
    def boom(_):
        raise KeyboardInterrupt
    assert run_session.confirmed(_args(), input_fn=boom, isatty=True) is False


# ---- owner decisions 2026-10-25 (D-101): confirmation for every real session, interval floor 1500 s for real hosts (D-102)
def _fake_real(monkeypatch):
    from core import site_guard
    monkeypatch.setattr(site_guard, "real_host", lambda *a, **k: "x")
    monkeypatch.setattr(site_guard, "session_info", lambda d: {"session_id": "s1", "allow_relogin": 0})
    monkeypatch.setenv("SITE_REAL_BASE_URL", "https://real.example/")
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(""))


def test_a_normal_real_session_also_needs_the_typed_confirmation(tmp_path, capsys, monkeypatch):
    _fake_real(monkeypatch)
    monkeypatch.setattr(run_session, "refusals", lambda *a, **k: [])

    def never(*a, **k):
        raise AssertionError("the monitor must not start without the confirmation")
    code = run_session.main(["--data-dir", str(tmp_path), "--db", str(tmp_path / "x.db")], runner=never)       # no --watch
    out = capsys.readouterr().out
    assert code == 2 and "SESSION PLAN" in out and "NOT CONFIRMED" in out


def test_a_normal_real_session_starts_with_yes(tmp_path, capsys, monkeypatch):
    _fake_real(monkeypatch)
    monkeypatch.setattr(run_session, "refusals", lambda *a, **k: [])
    started = []

    class Done:
        returncode = 0
    code = run_session.main(["--yes", "--data-dir", str(tmp_path), "--db", str(tmp_path / "x.db")], runner=lambda cmd, **k: started.append(cmd) or Done())
    capsys.readouterr()
    assert started and "--session" in started[0]


def test_real_session_refuses_an_interval_below_1500_but_the_rehearsal_does_not(tmp_path, monkeypatch):
    import argparse
    args = argparse.Namespace(rehearsal=False, minutes=60, leaks=10, reads=60, pages=1, base_url="https://real.example/", interval=600.0, session_path=None, db=str(tmp_path / "d.db"), watch=False)
    monkeypatch.setattr(run_session.preflight_window, "run_checks", lambda *a, **k: [])
    monkeypatch.setattr(run_session.site_guard, "session_info", lambda d: None)
    assert any("below the real-site minimum 1500" in r for r in run_session.refusals(args, tmp_path, "s1"))
    args.interval = 1499.0
    assert any("minimum" in r for r in run_session.refusals(args, tmp_path, "s1"))
    args.interval = 1500.0
    assert not any("minimum" in r for r in run_session.refusals(args, tmp_path, "s1"))
    args.interval = None                                                       # default 1800 +-20% stays allowed
    assert not any("minimum" in r for r in run_session.refusals(args, tmp_path, "s1"))
    args.rehearsal, args.base_url, args.interval = True, config.SITE_BASE_URL, 1.0
    assert not any("minimum" in r for r in run_session.refusals(args, tmp_path, "rehearsal"))


def test_run_monitor_refuses_a_short_interval_against_a_real_host_but_not_the_mock(tmp_path, capsys):
    from tools import run_monitor
    base = ["--start", "--db", str(tmp_path / "m.db"), "--data-dir", str(tmp_path)]
    assert run_monitor.main([*base, "--base-url", "https://real.example/", "--interval", "600"]) == 2
    assert "below the real-site minimum 1500" in capsys.readouterr().out
    assert config.REAL_MIN_INTERVAL_S == 1500 and config.REAL_MIN_INTERVAL_S * (1 - config.LIVE_JITTER) >= 1200 and config.LIVE_INTERVAL_SECONDS == 1800


def test_interval_floor_covers_background_pilot_and_nan_and_exempts_the_mock(tmp_path, capsys):
    import argparse
    from tools import run_monitor
    for extra in (["--background"], ["--pilot"], []):
        assert run_monitor.main(["--start", *extra, "--db", str(tmp_path / "m.db"), "--data-dir", str(tmp_path), "--base-url", "https://real.example/", "--interval", "600"]) == 2
        assert "below the real-site minimum" in capsys.readouterr().out
    assert run_monitor.main(["--start", "--db", str(tmp_path / "m.db"), "--data-dir", str(tmp_path), "--base-url", "https://real.example/", "--interval", "nan"]) == 2
    assert "below the real-site minimum" in capsys.readouterr().out
    args = argparse.Namespace(rehearsal=False, minutes=60, leaks=10, reads=60, pages=1, base_url="https://real.example/", interval=float("nan"), session_path=None, db=str(tmp_path / "d.db"), watch=False)
    from tools import run_session as rs
    assert any("minimum" in r for r in rs.refusals(args, tmp_path, "s1"))


# ---- owner order 2026-10-25 (D-102): fail-closed input, interval floor 1500, real --session only through run_session.py
def test_undecodable_or_non_yes_input_is_a_clear_no(capsys):
    def bad(_):
        raise UnicodeDecodeError("utf-8", b"\xd9", 0, 1, "invalid continuation byte")        # what input() raises for an Arabic-layout keystroke on a non-UTF-8 terminal
    assert run_session.confirmed(_args(), input_fn=bad, isatty=True) is False
    out = capsys.readouterr().out
    assert "treated as NO" in out and "UnicodeDecodeError" in out
    for answer in ("نعم", "yes please", "", "y", "ｙｅｓ", "yes\u200b"):
        assert run_session.confirmed(_args(), input_fn=lambda _, a=answer: a, isatty=True) is False
        assert "treated as NO" in capsys.readouterr().out
    assert run_session.confirmed(_args(), input_fn=lambda _: "  YES ", isatty=True) is True


def test_launch_record_binds_the_monitor_to_run_session(tmp_path):
    from core import session_launch
    nonce = session_launch.write(tmp_path, "s1")
    env = {session_launch.ENV_NAME: nonce}
    me = os.getpid()
    assert session_launch.verify(tmp_path, "s1", env=env, ppid=me) is True
    assert session_launch.verify(tmp_path, "s2", env=env, ppid=me) is False                 # another session id
    assert session_launch.verify(tmp_path, "s1", env={session_launch.ENV_NAME: "x" * 32}, ppid=me) is False       # wrong nonce
    assert session_launch.verify(tmp_path, "s1", env={}, ppid=me) is False                  # no nonce in the environment
    assert session_launch.verify(tmp_path, "s1", env=env, ppid=me + 1) is False             # parent is not the wrapper
    assert oct((tmp_path / session_launch.LAUNCH_NAME).stat().st_mode & 0o777) == "0o600"
    session_launch.clear(tmp_path)
    assert session_launch.verify(tmp_path, "s1", env=env, ppid=me) is False                 # record gone


def test_run_monitor_session_on_a_real_host_needs_the_launch_record_but_the_mock_does_not(tmp_path, capsys):
    from tools import run_monitor
    base = ["--start", "--session", "s1", "--db", str(tmp_path / "m.db"), "--data-dir", str(tmp_path), "--interval", "1500"]
    assert run_monitor.main([*base, "--base-url", "https://real.example/"]) == 2
    assert "must be started by tools/run_session.py" in capsys.readouterr().out


def test_run_session_hands_the_launch_nonce_to_a_real_monitor_and_removes_the_record(tmp_path, monkeypatch, capsys):
    from core import session_launch
    _fake_real(monkeypatch)
    monkeypatch.setattr(run_session, "refusals", lambda *a, **k: [])
    seen = {}

    class Done:
        returncode = 0

    def runner(cmd, **k):
        seen["env"] = k["env"]
        seen["record"] = (tmp_path / session_launch.LAUNCH_NAME).is_file()
        return Done()
    run_session.main(["--yes", "--data-dir", str(tmp_path), "--db", str(tmp_path / "x.db")], runner=runner)
    capsys.readouterr()
    assert seen["record"] and len(seen["env"][session_launch.ENV_NAME]) == 32
    assert not (tmp_path / session_launch.LAUNCH_NAME).exists()                             # cleaned in every exit path


def test_launch_record_replaces_a_symlink_and_a_wide_file_and_a_real_child_passes(tmp_path):
    from core import session_launch
    target = tmp_path / "elsewhere.txt"
    target.write_text("keep")
    link = tmp_path / session_launch.LAUNCH_NAME
    link.symlink_to(target)
    nonce = session_launch.write(tmp_path, "s1")
    assert target.read_text() == "keep" and not link.is_symlink() and oct(link.stat().st_mode & 0o777) == "0o600"
    link.chmod(0o644)
    session_launch.write(tmp_path, "s1")                                                    # an older wide-mode file is replaced, not reused
    assert oct(link.stat().st_mode & 0o777) == "0o600"
    code = ("import os, sys; from core import session_launch as s; sys.exit(0 if s.verify(sys.argv[1], 's1') else 3)")
    ok = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=str(config.ROOT), env={**os.environ, session_launch.ENV_NAME: json.loads(link.read_text())["nonce"]})
    assert ok.returncode == 0                                                               # a real child process: ppid == the writer's pid
    bad = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=str(config.ROOT), env={**os.environ, session_launch.ENV_NAME: nonce})
    assert bad.returncode == 3                                                              # the nonce of the previous record no longer matches


def test_sigterm_at_the_confirmation_prompt_closes_the_session_gate(tmp_path, capsys, monkeypatch):
    import signal
    from core import site_guard
    site_guard.write_signed_flag(tmp_path, site_guard.SESSION_GATE_FLAG, {"session_id": "s1", "allow_relogin": 0})
    assert (tmp_path / site_guard.SESSION_GATE_FLAG).exists()
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(""))
    monkeypatch.setattr(run_session.sys.stdin, "isatty", lambda: True, raising=False)

    def killed_while_waiting(_):
        os.kill(os.getpid(), signal.SIGTERM)             # the real signal, handled by the handler confirm_or_close installed
        time.sleep(1)
        raise AssertionError("the SIGTERM handler must have ended the prompt")
    args = _args()
    with pytest.raises(SystemExit) as exc:
        run_session.confirm_or_close(args, tmp_path, "s1", confirm=lambda a: run_session.confirmed(a, input_fn=killed_while_waiting, isatty=True))
    assert exc.value.code == 128 + signal.SIGTERM
    assert not (tmp_path / site_guard.SESSION_GATE_FLAG).exists() and (tmp_path / site_guard.SESSION_DONE_FLAG).exists()
    assert "gate was closed" in capsys.readouterr().out
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL or callable(signal.getsignal(signal.SIGTERM))


def test_a_plain_no_or_ctrl_c_keeps_the_gate_open_as_documented(tmp_path):
    from core import site_guard
    site_guard.write_signed_flag(tmp_path, site_guard.SESSION_GATE_FLAG, {"session_id": "s1", "allow_relogin": 0})
    assert run_session.confirm_or_close(_args(), tmp_path, "s1", confirm=lambda a: run_session.confirmed(a, input_fn=lambda _: "no", isatty=True)) is False
    assert (tmp_path / site_guard.SESSION_GATE_FLAG).exists() and not (tmp_path / site_guard.SESSION_DONE_FLAG).exists()


def test_run_monitor_gives_a_real_host_the_stage_1_pause_and_the_mock_none():
    """D-107: random 8-20 s between stage 1 thread reads on a REAL host; none on loopback."""
    import argparse
    from tools import run_monitor
    args = argparse.Namespace(session_max_leaks=5, session_max_pages=2, session="s1", session_watch=True, session_max_catchup=3)
    assert run_monitor.build_session_limits(args, 15, loopback=False)["catchup_delay"] == config.WATCH_CATCHUP_DELAY_S == (8, 20)
    assert run_monitor.build_session_limits(args, 15, loopback=True)["catchup_delay"] == (0, 0)
    args.session_watch = False
    assert run_monitor.build_session_limits(args, 15, loopback=False)["catchup"] == 0
