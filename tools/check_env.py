"""Print which .env variable NAMES are set. Never prints values."""
import os
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ["SITE_USERNAME", "SITE_PASSWORD", "NVIDIA_API_KEY"]
OPTIONAL = ["DISCORD_WEBHOOK_URL", "DASHBOARD_PORT", "DARKWATCH_AGENTS_DIR", "SITE_REAL_BASE_URL",
            "SESSION_STORAGE_PATH", "LLM_PROXY_URL"]


def main():
    env_file = ROOT / ".env"
    if not env_file.exists():
        print("MISSING .env file (owner must create it from .env.example)")
        return 1
    values = dotenv_values(env_file)
    missing = 0
    for name in REQUIRED:
        ok = bool((values.get(name) or os.environ.get(name) or "").strip())
        print(f"{name}: {'SET' if ok else 'MISSING'}")
        missing += not ok
    for name in OPTIONAL:
        print(f"{name}: {'SET' if (values.get(name) or '').strip() else 'unset'}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
