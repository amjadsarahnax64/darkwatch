import sqlite3
import subprocess
import sys
import textwrap

import pytest

from core import block_detector as bd
from core import db, discord_notify, rate_limiter

SITE = "https://site.example"


def obs(status=200, html="<html>ok</html>", url=SITE + "/forum/1", final_url=None, logged_in=True):
    return {"status": status, "url": url, "final_url": final_url or url, "html": html, "logged_in": logged_in}


# ---- rate limiter -------------------------------------------------------------------------
def test_limiter_file_and_single_row(tmp_path):
    path = rate_limiter.configure(tmp_path, scale=0.0)
    rate_limiter.wait_turn("read", sleep=lambda s: None)
    assert path == tmp_path / "rate_limiter.db"
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT id FROM site_rate_limiter").fetchall() == [(1,)]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO site_rate_limiter VALUES (2, 1.0)")
    assert not (tmp_path / "darkwatch.db").exists()


def test_limiter_spacing_ranges(tmp_path):
    rate_limiter.configure(tmp_path)
    slept = []
    clock = [1000.0]
    for kind, lo, hi in (("read", 2, 5), ("reply", 5, 15)):
        for _ in range(20):
            rate_limiter.wait_turn(kind, sleep=lambda s: (slept.append(s), clock.__setitem__(0, clock[0] + s)),
                                   now=lambda: clock[0])
            if len(slept) > 1:
                assert lo <= slept[-1] <= hi
        slept.clear()


def test_limiter_rejects_unknown_kind(tmp_path):
    rate_limiter.configure(tmp_path)
    with pytest.raises(ValueError):
        rate_limiter.wait_turn("write")


def test_limiter_two_processes_serialised(tmp_path):
    script = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(db.config.ROOT)!r})
        from core import rate_limiter
        rate_limiter.configure({str(tmp_path)!r}, scale=0.1)
        for _ in range(3):
            rate_limiter.wait_turn("read"); print(time.time())
    """)
    procs = [subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True) for _ in range(2)]
    stamps = sorted(float(x) for p in procs for x in p.communicate()[0].split())
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert len(stamps) == 6 and min(gaps) >= 0.2 - 0.05 and max(gaps) <= 0.5 + 1.5


# ---- block detector -----------------------------------------------------------------------
BENIGN = {
    "normal": [obs()], "404": [obs(status=404)],
    "cookie": [obs(html="<div id='cookie-banner'>We use cookies <button>Accept</button></div>")],
    "age gate": [obs(html="<div class='age-gate'>You must be 18+ <button>I am 18+</button></div>")],
    "logged-out login redirect": [obs(final_url=SITE + "/login", logged_in=False)],
    "two 403 then ok": [obs(status=403), obs(status=403), obs()],
    "interleaved 429": [obs(status=429), obs(), obs(status=429), obs(), obs(status=429)],
    "post quoting recaptcha": [obs(html="<html><title>Thread</title><div class='post'>" + "how to bypass recaptcha " * 100 + "</div></html>")],
    "post quoting ban text": [obs(html="<html><title>Thread</title><div class='post'>" + "you are banned from reddit " * 100 + "</div></html>")],
    "login-help thread": [obs(final_url=SITE + "/login-help-thread", logged_in=True)],
}
BLOCKS = {
    "three 403": [obs(status=403)] * 3, "three 429": [obs(status=429)] * 3,
    "recaptcha": [obs(html="<div class='g-recaptcha'></div>")],
    "hcaptcha": [obs(html="<script src='https://js.hcaptcha.com/1/api.js'></script>")],
    "turnstile": [obs(html="<script src='https://challenges.cloudflare.com/turnstile/v0/api.js'></script>")],
    "human text": [obs(html="<h1>Please verify you are human</h1>")],
    "arabic human text": [obs(html="<h1>أثبت إنك إنسان</h1>")],
    "block text": [obs(html="<h1>You have been blocked</h1>")],
    "suspended": [obs(html="Your account has been suspended")],
    "alternating 403/200": [obs(status=403), obs()] * 6,
    "cloudflare just a moment": [obs(status=503, html="<html><head><title>Just a moment...</title></head><body>" + "x " * 3000 + "</body></html>")],
    "ddos-guard": [obs(status=403, html="<html><title>DDoS-Guard</title></html>")],
    "cloudflare 1020": [obs(status=403, html="<html><title>Attention Required! | Cloudflare</title><body>Error 1020</body></html>")],
    "too many requests": [obs(status=200, html="<html><title>Too Many Requests</title></html>")],
    "image captcha": [obs(html="<form><img src='/captcha.php?id=1'><input name='imagestring'></form>")],
    "odd redirect": [obs(final_url=SITE + "/member.php?action=login", logged_in=True)],
}


@pytest.mark.parametrize("name", BENIGN)
def test_detector_benign(name):
    det = bd.BlockDetector()
    assert not any(det.observe(o)["blocked"] for o in BENIGN[name])


@pytest.mark.parametrize("name", BLOCKS)
def test_detector_blocks(name):
    det = bd.BlockDetector()
    assert any(det.observe(o)["blocked"] for o in BLOCKS[name])


def test_login_page_itself_is_not_a_redirect():
    assert not bd.BlockDetector().observe(obs(url=SITE + "/login", final_url=SITE + "/login"))["blocked"]


def test_block_source():
    assert bd.block_source("http://127.0.0.1:8765/x") == "mock"
    assert bd.block_source("https://darkforums.as/x") == "real"


def test_block_effects_flag_alert_discord_banner(tmp_path, capsys):
    main_db = tmp_path / "main.db"
    db.init_db(main_db)
    sent = []
    mon = bd.BlockMonitor(data_dir=tmp_path, db_path=main_db, notify=sent.append)
    with pytest.raises(bd.BlockedError):
        mon.check(obs(url="http://127.0.0.1:8765/t", html="<div class='g-recaptcha'></div>"))
    assert (tmp_path / "BLOCKED.flag").read_text().splitlines()[0] == "source=mock"
    assert len(sent) == 1 and "BLOCK DETECTED" in capsys.readouterr().out
    assert sent[0].startswith("[DarkWatch][CRITICAL] block detected | site=darkforums | source=mock | reason=captcha_or_human_check | time=")
    row = db.connect(main_db).execute("SELECT alert_type, severity FROM alerts").fetchone()
    assert tuple(row) == ("system_block", "critical")
    with pytest.raises(bd.BlockedError):  # startup / further requests refused while the flag exists
        mon.check(obs())


def test_benign_creates_nothing(tmp_path):
    sent = []
    mon = bd.BlockMonitor(data_dir=tmp_path, notify=sent.append)
    mon.check(obs(html="<div id='cookie-banner'>cookies</div>"))
    assert not (tmp_path / "BLOCKED.flag").exists() and not sent


def test_guard_startup(tmp_path):
    bd.guard_startup(tmp_path)
    (tmp_path / "BLOCKED.flag").write_text("x")
    with pytest.raises(bd.BlockedError):
        bd.guard_startup(tmp_path)


def test_effects_survive_failing_discord(tmp_path):
    def boom(_):
        raise RuntimeError("down")
    bd.handle_block("test", data_dir=tmp_path, notify=boom, printer=lambda *_: None)
    assert (tmp_path / "BLOCKED.flag").exists()


# ---- discord ------------------------------------------------------------------------------
def test_discord_uses_env_and_never_raises(monkeypatch):
    calls = []
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://hook.invalid/x")
    assert discord_notify.send_alert("hi", sender=lambda url, text: calls.append((url, text)))
    assert calls[0] == ("https://hook.invalid/x", "hi")
    assert discord_notify.send_alert("hi", sender=lambda *_: 1 / 0) is False


def test_flag_write_failure_still_alerts(tmp_path):
    sent = []
    bad = tmp_path / "file_not_dir"
    bad.write_text("x")
    with pytest.raises(OSError):
        bd.handle_block("t", data_dir=bad, notify=sent.append, printer=lambda *_: None)
    assert sent


def test_discord_never_leaks_webhook(monkeypatch, caplog):
    import logging
    import requests
    secret_url = "https://discord.invalid/api/webhooks/123/SECRET_TOKEN"
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", secret_url)

    def raising_post(url, **kw):  # like requests: the exception text contains the full URL
        raise requests.ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: {url}")

    monkeypatch.setattr(requests, "post", raising_post)
    with caplog.at_level(logging.DEBUG):
        ok, detail = discord_notify.send_alert_status("x")
    assert not ok and detail == "ConnectionError"
    assert "SECRET_TOKEN" not in detail and "SECRET_TOKEN" not in caplog.text

    class Resp:
        status_code = 404
    monkeypatch.setattr(requests, "post", lambda url, **kw: Resp())
    with caplog.at_level(logging.DEBUG):
        ok, detail = discord_notify.send_alert_status("x")
    assert (ok, detail) == (False, "HTTP 404") and "SECRET_TOKEN" not in caplog.text


def test_format_alert():
    text = discord_notify.format_alert("critical", "script stopped", site="darkforums")
    assert text.startswith("[DarkWatch][CRITICAL] script stopped | site=darkforums | time=")
