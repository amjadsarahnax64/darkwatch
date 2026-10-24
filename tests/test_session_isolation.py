"""D-086: while a SESSION gate is open, only the session process itself may read the real site, and only through the session's counter and cap. Every other entry point is tried against
a signed, open session flag (PILOT_DONE.flag present) and must be refused BEFORE any network (the suite's network guard is the safety net). Synthetic host: forum.example.invalid."""
import os
import subprocess
import sys

import pytest

from adapters.darkforums import auth, reply
from core import config, fetch, rate_limiter, request_budget, site_guard

REAL = "https://forum.example.invalid"


@pytest.fixture
def opened(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example.invalid")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    (tmp_path / site_guard.DONE_FLAG).write_text("{}")                                  # the pilot is over, as in real life
    site_guard.write_signed_flag(tmp_path, site_guard.SESSION_GATE_FLAG, {"session_id": "s1"})
    site_guard.ledger_append(tmp_path, {"event": "request", "id": "h", "historical": True, "host": "forum.example.invalid", "ts": "2026-10-17T16:38:00Z"})
    assert site_guard.session_flag_open(tmp_path)
    yield tmp_path
    rate_limiter.configure(None)


def test_every_direct_call_is_refused_when_the_process_is_not_the_session(opened):
    for method in ("GET", "HEAD", "POST"):
        with pytest.raises(site_guard.RealSiteRefused):
            site_guard.check_url_allowed(REAL + "/forumdisplay.php", method, data_dir=opened, allow_login_post=True)
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(REAL + "/forumdisplay.php", data_dir=opened, pace=False)                       # any direct fetch_page call (monitor, backfill and reply layers all use it)
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(REAL + "/member.php", method="POST", data={"x": "y"}, allow_login_post=True, data_dir=opened, pace=False)      # the login POST
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_image_bytes(REAL + "/img/a.png", data_dir=opened)                                  # image fetch
    with pytest.raises(site_guard.RealSiteRefused):
        auth.login(str(opened / "x.json"), base_url=REAL, data_dir=opened, notify=lambda m: None)       # automatic login
    assert not site_guard.gate_open(opened) and not site_guard.reply_switch_on(opened)


def test_the_reply_layer_and_the_capture_tool_are_closed_too(opened, monkeypatch):
    assert not site_guard.gate_open(opened)                                                              # adapters/darkforums/reply.py:180 refuses on exactly this
    from tools import capture_samples
    with pytest.raises(capture_samples.CaptureStop, match="phase-6 sample capture is over"):
        capture_samples.check_preconditions(data_dir=opened)
    (opened / site_guard.SESSION_GATE_FLAG).unlink()
    with pytest.raises(capture_samples.CaptureStop, match="phase-6 sample capture is over"):           # PILOT_DONE.flag alone is enough
        capture_samples.check_preconditions(data_dir=opened)


def run_tool(opened, *argv):
    env = dict(os.environ, SITE_REAL_BASE_URL=REAL, SITE_USERNAME="u", SITE_PASSWORD="p")
    return subprocess.run([sys.executable, *argv], cwd=config.ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_the_command_line_tools_refuse_before_any_request(opened):
    out = run_tool(opened, "tools/run_monitor.py", "--start", "--db", str(opened / "d.db"), "--data-dir", str(opened), "--base-url", REAL, "--max-cycles", "1")
    assert out.returncode == 2 and "REFUSED" in out.stdout                                              # run_monitor --start WITHOUT --session
    out = run_tool(opened, "tools/run_monitor.py", "--start", "--pilot", "--db", str(opened / "d.db"), "--data-dir", str(opened), "--base-url", REAL)
    assert out.returncode == 2 and "REFUSED" in out.stdout
    out = run_tool(opened, "tools/run_backfill.py", "--start", "--db", str(opened / "d.db"), "--data-dir", str(opened), "--base-url", REAL, "--max-pages", "1")
    assert out.returncode != 0 and ("REFUSED" in out.stdout + out.stderr or "RealSiteRefused" in out.stdout + out.stderr)
    out = run_tool(opened, "tools/run_replies.py", "--start", "--db", str(opened / "d.db"), "--data-dir", str(opened), "--base-url", REAL)
    assert out.returncode != 0 and "REFUSED" in out.stdout + out.stderr
    # a --session start needs the session id of the signed flag AND the owner's gate: a wrong id is refused
    out = run_tool(opened, "tools/run_monitor.py", "--start", "--session", "s-other", "--db", str(opened / "d.db"), "--data-dir", str(opened), "--base-url", REAL)
    assert out.returncode == 2 and "REFUSED" in out.stdout
    assert not (opened / "d.db").exists() or not site_guard.ledger_breakdown(opened)["documents"]       # nothing went out


def test_the_session_process_itself_may_read_only_through_its_own_cap(opened):
    site_guard.activate_session("s1")
    assert site_guard.gate_open(opened)
    rate_limiter.configure(opened, scale=0.0)                                                            # a session process whose limiter has no session cap
    with pytest.raises(site_guard.RealSiteRefused, match="session's own read counter"):
        fetch.fetch_page(REAL + "/forumdisplay.php", data_dir=opened, pace=False)
    rate_limiter.configure(opened, scale=0.0, pilot_cap=60)                                              # the pilot counter is not the session counter
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(REAL + "/forumdisplay.php", data_dir=opened, pace=False)
    rate_limiter.configure(opened, scale=0.0, pilot_cap=60, cap_kind="session:other")
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(REAL + "/forumdisplay.php", data_dir=opened, pace=False)
    rate_limiter.configure(opened, scale=0.0, pilot_cap=60, cap_kind="session:s1")
    assert rate_limiter.require_session_cap("s1") is None                                                # configured correctly: the request would go out (not attempted here)
    assert request_budget.total_used(opened, "pilot") == 0


def test_a_closed_session_gives_the_process_nothing_even_if_it_activated(opened):
    site_guard.activate_session("s1")
    site_guard.close_session(opened, "done", "s1")
    assert not site_guard.gate_open(opened)
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(REAL + "/x", "GET", data_dir=opened)
