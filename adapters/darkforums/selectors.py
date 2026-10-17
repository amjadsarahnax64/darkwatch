"""Configurable site paths/markers (config/darkforums_selectors.yaml, mock defaults)."""
from pathlib import Path

import yaml

from core import config

SELECTORS_PATH = config.ROOT / "config" / "darkforums_selectors.yaml"
DEFAULTS = {
    "login_path": "/member.php?action=login",
    "login_post_path": "/member.php",
    "username_field": "username",
    "password_field": "password",
    "remember_field": "remember",
    "protected_path": "/usercp.php",
    "logged_in_marker": "member.php?action=logout",
    "invalid_login_text": ["Invalid username or password"],
    "twofactor_text": ["two-factor", "2fa", "verification code"],
    "hidden_content_css": [],
}


def load(path=SELECTORS_PATH):
    data = dict(DEFAULTS)
    if Path(path).is_file():
        data.update(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})
    return data
