"""Owner tool (P3.M1): send ONE test alert through core.discord_notify. Prints only OK or FAILED + detail.

Never prints the webhook URL and never touches data/BLOCKED.flag.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import discord_notify  # noqa: E402

if __name__ == "__main__":
    ok, detail = discord_notify.send_alert_status("DarkWatch test alert - ignore")
    print(("OK " if ok else "FAILED ") + detail)
    sys.exit(0 if ok else 1)
