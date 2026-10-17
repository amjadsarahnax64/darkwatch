"""Discord emergency alerts (operational emergencies only: block, CAPTCHA, script stop, crash).

The webhook URL comes from the environment / .env (DISCORD_WEBHOOK_URL), never from code.
Leak results never go to Discord. Message format is deferred by the owner.
"""
import logging
import os

import requests
from dotenv import load_dotenv

from core import config

log = logging.getLogger(__name__)
WEBHOOK_ENV = "DISCORD_WEBHOOK_URL"


def _default_sender(url, content):
    resp = requests.post(url, json={"content": content[:1900]}, timeout=10)
    resp.raise_for_status()


def send_alert(message, *, sender=None, webhook_url=None):
    """Send an urgent alert. Returns True if sent. Never raises (an alert failure must not hide the block)."""
    load_dotenv(config.ROOT / ".env")
    url = webhook_url or os.environ.get(WEBHOOK_ENV, "").strip()
    if not url and sender is None:
        log.warning("Discord webhook not configured; alert not sent")
        return False
    try:
        (sender or _default_sender)(url, f"[DarkWatch URGENT] {message}")
        return True
    except Exception as exc:  # noqa: BLE001 - alerting is best effort
        log.warning("Discord alert failed: %s", type(exc).__name__)
        return False
