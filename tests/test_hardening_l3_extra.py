"""Hardening L3 (mutation testing), part 3: the last gaps found by the second round."""
import json
import types

import pytest

from adapters.darkforums.thread_scraper import ThreadData
from core import backfill, block_detector, config, db, llm_client
from tests.test_monitor import FakeSite, env  # noqa: F401
from tools import run_replies


def _observe(html):
    return block_detector.BlockDetector().observe({"status": 200, "url": "http://127.0.0.1/x", "final_url": "http://127.0.0.1/x", "html": html})


@pytest.mark.parametrize("marker", ["cf-browser-verification", "cf-chl-bypass", "/cdn-cgi/challenge-platform/h/b", "ddos-guard.net"])
def test_challenge_markup_blocks_even_on_a_long_page_without_any_challenge_wording(marker):
    # BD09: the page is too long for the wording check (> SHORT_PAGE_CHARS visible characters); only the markup can give it away
    page = f"<html><head><title>Site</title></head><body><div data-x='{marker}'></div>" + "lorem ipsum dolor " * 300 + "</body></html>"
    assert _observe(page)["blocked"] is True
    forum = ("<html><body><div class='post_body'>I saw " + marker + " in the wild</div>" + "lorem ipsum " * 300 + "</body></html>")
    assert _observe(forum)["blocked"] is False  # a forum post that merely quotes it must not stop the system


def test_kill_switch_file_names_are_the_documented_ones():
    # CF06: RUNBOOK_AR.md / the dashboard / block_detector.kill_flag all rely on these exact names
    assert {k: v.name for k, v in config.KILL_SWITCH_FILES.items()} == {"reply": "KILL_REPLY.flag", "backfill": "KILL_BACKFILL.flag", "live": "KILL_LIVE.flag"}


def test_no_allow_listed_model_is_a_clear_error_and_nothing_is_sent():
    # LC03
    sent = []
    with pytest.raises(llm_client.LLMUnavailableError, match="no allow-listed model"):
        llm_client.call_llm("other/not-allowed-model", [], chain=["other/not-allowed-model"], transport=lambda *a: sent.append(a) or "x")
    assert sent == []


def test_malformed_reply_timestamps_fall_back_to_the_stricter_first_hour_ramp(env):
    # RP24: if the first reply time cannot be read, the ramp (10/hour) applies, not the normal 20/hour
    from adapters.darkforums import reply
    from tests.test_reply import queued_leak
    conn, _, _ = env
    lid = queued_leak(conn)
    site = conn.execute("SELECT site_id FROM leaks WHERE id = ?", (lid,)).fetchone()[0]
    for i in range(config.REPLY_FIRST_HOUR_MAX):
        conn.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) "
                     "VALUES (?, ?, ?, 'reply', 'x', '2099-99-99 99:99:99', 'success')", (site, lid, f"bad-{i}"))
    conn.commit()
    assert "first-hour ramp" in (reply.check_caps(conn) or "")


def test_a_retried_failed_thread_is_stored_as_backfill(env):
    # BF11: the retry path of the backfill has its own store_thread call
    conn, site, _ = env

    class Flaky(FakeSite):
        def list_source(self, n):
            page = super().list_source(n)
            page.total_pages = 1
            return page

        def thread_source(self, row):
            if row.source_post_id == "t-2" and not getattr(self, "healed", False):
                raise ValueError("broken once")
            return super().thread_source(row)
    fake = Flaky([[3, 2, 1]])
    first = backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert len(first.thread_errors) == 1 and conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 2
    fake.healed = True
    backfill.run_backfill(conn, site, fake.list_source, fake.thread_source)
    assert dict(conn.execute("SELECT external_id, origin FROM leaks").fetchall()) == {"t-1": "backfill", "t-2": "backfill", "t-3": "backfill"}


def test_a_blocked_system_does_not_even_touch_the_database_when_replies_are_started(tmp_path, monkeypatch):
    # TL15
    (tmp_path / "BLOCKED.flag").write_text("x")
    monkeypatch.setattr(db, "migrate_if_needed", lambda *a, **k: pytest.fail("the database must not be touched while BLOCKED.flag exists"))
    assert run_replies.main(["--start", "--db", str(tmp_path / "t.db"), "--data-dir", str(tmp_path)]) == 2


def test_the_monitor_writes_a_heartbeat_the_dashboard_can_read(env):
    # SC21: the dashboard decides "stale" from this value
    from core import checkpoints, scheduler
    from tests.test_monitor import make_monitor
    conn, _, tmp = env
    mon, clock, _ = make_monitor(tmp, conn, lambda guard: {})
    mon.run(max_cycles=1)
    beat = float(checkpoints.get(conn, "monitor_heartbeat"))
    assert abs(beat - clock.now) < 3000 and beat > 1_800_000_000
    state = scheduler.read_state(conn, tmp, now=lambda: beat + 5)
    assert state["heartbeat_age"] == pytest.approx(5.0)


@pytest.mark.parametrize("port", ["8080", "8081"])
def test_the_dashboard_can_never_be_configured_onto_a_proxy_port(port):
    # CF08: the guard lives in config.py; checked in a fresh interpreter because it runs at import time
    import os
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-c", "import core.config"], cwd=config.ROOT, capture_output=True, text=True,
                       env={**os.environ, "DASHBOARD_PORT": port, "PYTHONPATH": str(config.ROOT)})
    assert r.returncode != 0 and "dashboard must never use the proxy ports" in r.stderr
    ok = subprocess.run([sys.executable, "-c", "import core.config"], cwd=config.ROOT, capture_output=True, text=True,
                        env={**os.environ, "DASHBOARD_PORT": "8090", "PYTHONPATH": str(config.ROOT)})
    assert ok.returncode == 0
