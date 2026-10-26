"""Discord emergency alerts (operational emergencies only: block, CAPTCHA, script stop, crash).

The webhook URL comes from the environment / .env (DISCORD_WEBHOOK_URL), never from code, and is
never logged or printed: failures report only the exception class and the HTTP status code (a
requests exception string contains the full URL, i.e. the token). Leak content never goes to Discord.
"""
import logging
import os
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

from core import config

log = logging.getLogger(__name__)
WEBHOOK_ENV = "DISCORD_WEBHOOK_URL"
SITE_NAME = "darkforums"


def format_alert(severity, event, **fields):
    """Fixed short format: [DarkWatch][SEVERITY] event | k=v | ... | time=UTC"""
    parts = [f"[DarkWatch][{severity.upper()}] {event}"]
    parts += [f"{k}={v}" for k, v in fields.items()]
    parts.append("time=" + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"))
    return " | ".join(parts)


def format_block_alert(reason, source):
    return format_alert("CRITICAL", "block detected", site=SITE_NAME, source=source, reason=reason)


def _default_sender(url, content):
    """POST the message; return the HTTP status code. Never raises HTTPError with the URL in it."""
    return requests.post(url, json={"content": content[:1900]}, timeout=10).status_code


def send_alert_status(message, *, sender=None, webhook_url=None):
    """Send `message` as is. Returns (ok, detail); detail is 'HTTP <code>' or an exception class name.
    DARKWATCH_DISCORD_MODE=dryrun (rehearsals): the message is appended to DARKWATCH_DISCORD_DRYRUN_FILE (if set) and NOTHING is sent; .env is not even read.
    D-107: in analysis-only mode (BLOCKED.flag ignored for local text analysis) nothing is sent either - no network at all."""
    from core import analysis_mode
    if analysis_mode.is_on():
        return False, "analysis-only: no network"
    if os.environ.get("DARKWATCH_DISCORD_MODE", "").strip().lower() == "dryrun" and sender is None and webhook_url is None:
        from core import site_guard
        if site_guard.gate_open(None):        # a dry-run left in the environment must never swallow a REAL alert while the pilot gate is open (audit M4)
            log.warning("DARKWATCH_DISCORD_MODE=dryrun is set while the pilot gate is open: the alert was NOT delivered")
            return False, "dry-run refused: gate open"
        target = os.environ.get("DARKWATCH_DISCORD_DRYRUN_FILE")
        if target:
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(message + "\n")
        return True, "dry-run"
    load_dotenv(config.ROOT / ".env")
    url = webhook_url or os.environ.get(WEBHOOK_ENV, "").strip()
    if not url and sender is None:
        return False, "webhook not configured"
    try:
        status = (sender or _default_sender)(url, message)
    except Exception as exc:  # noqa: BLE001 - never str(exc): it may contain the URL
        detail = f"{type(exc).__name__}"
        log.warning("Discord alert failed: %s", detail)
        return False, detail
    if isinstance(status, int):
        ok = 200 <= status < 300
        if not ok:
            log.warning("Discord alert failed: HTTP %s", status)
        return ok, f"HTTP {status}"
    return True, "sent"


def send_alert(message, *, sender=None, webhook_url=None):
    """Best-effort alert; returns True if sent. Never raises (must not hide the block)."""
    return send_alert_status(message, sender=sender, webhook_url=webhook_url)[0]
