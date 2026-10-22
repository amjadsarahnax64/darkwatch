"""D-061: the signed gate and the reply switch auto-expire after PILOT_GATE_TTL_S (6 h); the age comes from the SIGNED opened_at, so it cannot be refreshed by touching the file."""
import json
import os
import time

from core import config, site_guard


def _write_aged(tmp_path, name, age_s):
    path = site_guard.write_signed_flag(tmp_path, name)
    return path


def test_ttl_is_six_hours():
    assert config.PILOT_GATE_TTL_S == 6 * 3600


def test_a_fresh_gate_is_open_an_old_one_is_not(tmp_path, monkeypatch):
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    site_guard.write_signed_flag(tmp_path, site_guard.REPLY_ON_FLAG)
    assert site_guard.gate_open(tmp_path) and site_guard.reply_switch_on(tmp_path)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 6 * 3600 - 60)
    assert site_guard.gate_open(tmp_path) and site_guard.reply_switch_on(tmp_path)          # 5 h 59 min: still open
    monkeypatch.setattr(time, "time", lambda: real() + 6 * 3600 + 120)
    assert not site_guard.gate_open(tmp_path) and not site_guard.reply_switch_on(tmp_path)  # expired together


def test_touching_the_file_does_not_refresh_it(tmp_path, monkeypatch):
    path = site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 7 * 3600)
    os.utime(path, (real() + 7 * 3600, real() + 7 * 3600))
    assert not site_guard.gate_open(tmp_path)


def test_editing_opened_at_breaks_the_signature(tmp_path, monkeypatch):
    path = site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    payload = json.loads(path.read_text())
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 7 * 3600)
    payload["opened_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    path.write_text(json.dumps(payload))
    assert not site_guard.gate_open(tmp_path)


def test_a_flag_dated_in_the_future_is_not_open(tmp_path, monkeypatch):
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() - 3600)
    assert not site_guard.gate_open(tmp_path)


def test_an_expired_gate_refuses_a_real_host_and_real_images(tmp_path, monkeypatch):
    import pytest
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 7 * 3600)
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed("https://forum.example.invalid/x", data_dir=tmp_path)
