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
    "login_cookie_names": ["mybbuser", "sid", "mock_sid"],   # D-086: cookies whose expiry matters for renewal (names only are ever read, never values)
    "invalid_login_text": ["Invalid username or password"],
    "twofactor_text": ["two-factor", "2fa", "verification code"],
    "hidden_content_css": [],
    "revealed_content_css": [],
    "reply_form_css": "form[action*='newreply.php']",
    "reply_message_field": "message",
}


def load(path=SELECTORS_PATH):
    data = dict(DEFAULTS)
    if Path(path).is_file():
        data.update(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})
    return data


# The mock forum's own structure (known, so replies on the mock work). The REAL pair stays empty in the yaml until a
# locked real thread has been seen: then every real-host reply is refused (fail closed, D-027).
MOCK_REPLY_STRUCTURE = {"hidden_content_css": ["div.hidden-lock"], "revealed_content_css": ["div.hidden-content"]}
