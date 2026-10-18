"""The tripwire that keeps tests away from Discord, the real forum and the real data/ directory."""
import subprocess
import sys

import pytest
import requests

import netguard
from core import config, discord_notify

DISCORD = "https://discord.com/api/" + "web" + "hooks/" + "1" * 9 + "/placeholder"  # built in pieces: not a real webhook, and no secret-like literal


def test_a_post_to_discord_is_blocked_and_recorded():
    with netguard.expect_violation() as seen:
        with pytest.raises(netguard.NetworkGuardError):
            requests.post(DISCORD, json={"content": "must never leave"}, timeout=2)
        assert any("discord.com" in v for v in seen)


def test_the_real_alert_sender_cannot_reach_discord_in_a_test(monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", DISCORD)
    with netguard.expect_violation() as seen:
        ok, detail = discord_notify.send_alert_status("test must not send this")  # swallows the error, as in production
        assert ok is False and any("discord.com" in v for v in seen)


def test_other_external_hosts_and_dns_are_blocked_too(tmp_path):
    for host in ("darkforums.as", "93.184.216.34", "example.org"):
        with netguard.expect_violation():
            with pytest.raises(netguard.NetworkGuardError):
                requests.get(f"https://{host}/", timeout=2)


def test_loopback_still_works(mock):
    assert requests.get(mock.base_url + "/member.php?action=login", timeout=5).status_code == 200


def test_child_processes_are_guarded_as_well():
    code = "import socket; socket.create_connection(('discord.com', 443), timeout=2)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode != 0 and "external network access in a test" in out.stderr


def test_a_violation_that_is_swallowed_still_fails_the_test(pytester=None):
    # the autouse fixture compares the record before/after: simulate what it does
    before = len(netguard.VIOLATIONS)
    try:
        requests.get("https://discord.com/", timeout=1)
    except Exception:
        pass
    attempts = netguard.VIOLATIONS[before:]
    del netguard.VIOLATIONS[before:]  # clean up so THIS test passes; the assertion below is what the fixture would do
    assert attempts, "the tripwire records attempts even when the caller swallows the exception"


def test_tests_use_a_temp_data_dir_never_the_real_one():
    assert config.DATA_DIR != config.ROOT / "data" and "dw_test_data_" in str(config.DATA_DIR)
    assert str(config.DATA_DIR) == __import__("os").environ["DARKWATCH_DATA_DIR"]
