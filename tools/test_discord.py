"""Owner tool (P3.M1): send ONE test message to the Discord channel from DISCORD_WEBHOOK_URL in .env."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import discord_notify  # noqa: E402

if __name__ == "__main__":
    sent = discord_notify.send_alert("TEST alert from tools/test_discord.py (no block happened).")
    print("sent" if sent else "NOT sent (webhook missing or request failed)")
    sys.exit(0 if sent else 1)
