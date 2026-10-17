import subprocess
from pathlib import Path

from core import config

ROOT = Path(__file__).resolve().parent.parent


def test_kill_switches_and_ports():
    assert config.ENABLE_AUTO_REPLY is False
    assert config.DASHBOARD_PORT not in (8080, 8081)
    assert config.SITE_BASE_URL.startswith("http://127.0.0.1:")
    assert set(config.KILL_SWITCH_FILES) == {"reply", "backfill", "live"}


def test_env_is_gitignored():
    out = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0


def test_env_example_has_names_only():
    for line in (ROOT / ".env.example").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            name, _, value = line.partition("=")
            if name in ("SITE_USERNAME", "SITE_PASSWORD", "NVIDIA_API_KEY", "DISCORD_WEBHOOK_URL"):
                assert not value.split("#")[0].strip()
