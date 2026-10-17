"""Block detector: checks EVERY site response (read or reply). Any block = full stop.

Triggers: 403/429 more than twice in a row, recaptcha/hcaptcha/turnstile or 'verify you are human',
explicit block/suspension text, an unexpected redirect to the login page while the session is
healthy. Ordinary UI (cookie banner, age gate, 404, login redirect while logged out) never trips it.
On a block: data/BLOCKED.flag, alerts(system_block, critical), console banner, Discord alert.
No bypass of any kind.
"""
import ipaddress
import re
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse

from core import config, discord_notify

FLAG_NAME = "BLOCKED.flag"
STATUS_STREAK_LIMIT = 2  # blocked on the 3rd consecutive 403/429 ("more than twice")

_CAPTCHA = re.compile(
    r"recaptcha|hcaptcha|challenges\.cloudflare\.com/turnstile|cf-turnstile"
    r"|verify\s+(that\s+)?you\s+are\s+(a\s+)?human|are\s+you\s+a\s+robot|أثبت\s+(إنك|أنك|انك)\s+(إنسان|انسان)",
    re.I)
_BLOCK_TEXT = re.compile(
    r"you\s+(have\s+been|are)\s+(blocked|banned)|your\s+(account|ip(\s+address)?)\s+(has\s+been|was)\s+"
    r"(suspended|banned|blocked|disabled)|access\s+has\s+been\s+(blocked|restricted)"
    r"|تم\s+حظر(ك|\s+حسابك)|تم\s+تعليق\s+حسابك",
    re.I)
_LOGIN_PATH = re.compile(r"/login\b|action=login|member\.php\?action=login|/signin\b", re.I)


class BlockedError(RuntimeError):
    """Raised at startup / before a request while BLOCKED.flag exists."""


def _is_login(url):
    return bool(url) and bool(_LOGIN_PATH.search(url))


class BlockDetector:
    def __init__(self):
        self.reset()

    def reset(self):
        self._streak = 0

    def observe(self, obs):
        """obs = {status, url, final_url, html, logged_in}. Returns {'blocked': bool, 'reason': str|None}."""
        status = int(obs.get("status") or 0)
        html = obs.get("html") or ""
        url, final_url = obs.get("url") or "", obs.get("final_url") or obs.get("url") or ""

        if status in (403, 429):
            self._streak += 1
            if self._streak > STATUS_STREAK_LIMIT:
                return {"blocked": True, "reason": f"repeated_http_{status}"}
        else:
            self._streak = 0
        if _CAPTCHA.search(html):
            return {"blocked": True, "reason": "captcha_or_human_check"}
        if _BLOCK_TEXT.search(html):
            return {"blocked": True, "reason": "explicit_block_text"}
        if obs.get("logged_in") and _is_login(final_url) and not _is_login(url):
            return {"blocked": True, "reason": "unexpected_login_redirect_with_valid_session"}
        return {"blocked": False, "reason": None}


def block_source(url):
    """'mock' for loopback hosts, 'real' otherwise (decided from the host)."""
    host = urlparse(url or "").hostname or ""
    try:
        return "mock" if ipaddress.ip_address(host).is_loopback else "real"
    except ValueError:
        return "mock" if host == "localhost" else "real"


def flag_path(data_dir=None):
    return (config.DATA_DIR if data_dir is None else Path(data_dir)) / FLAG_NAME


def is_blocked(data_dir=None):
    return flag_path(data_dir).exists()


def guard_startup(data_dir=None):
    """Refuse to start/continue while BLOCKED.flag exists (only the owner deletes it)."""
    if is_blocked(data_dir):
        raise BlockedError(f"{flag_path(data_dir)} exists: a block was detected; owner must verify and delete it")


def handle_block(reason, *, url="", data_dir=None, db_path=None, notify=None, printer=print):
    """Full stop effects. Each effect is isolated so one failing cannot skip the others (flag first)."""
    notify = notify or discord_notify.send_alert
    path = flag_path(data_dir)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    message = f"BLOCK detected ({reason}) on {block_source(url)} site. All scraping stopped; delete BLOCKED.flag after checking."
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"source={block_source(url)}\nreason={reason}\ntime={stamp}\n", encoding="utf-8")
    printer("=" * 70)
    printer(f"!!! BLOCK DETECTED: {reason} -- ALL ACTIVITY STOPPED (data/{FLAG_NAME} created) !!!")
    printer("=" * 70)
    if db_path is not None:
        try:
            from core import db
            conn = db.connect(db_path)
            with conn:
                conn.execute("INSERT INTO alerts (alert_type, severity, message, created_at) VALUES ('system_block','critical',?,?)",
                             (message, stamp))
            conn.close()
        except Exception as exc:  # noqa: BLE001
            printer(f"could not record alert in DB: {type(exc).__name__}")
    try:
        notify(message)
    except Exception as exc:  # noqa: BLE001
        printer(f"Discord alert failed: {type(exc).__name__}")
    return path


class BlockMonitor:
    """Detector + effects. check(obs) must be called for every response; raises BlockedError on a block."""

    def __init__(self, data_dir=None, db_path=None, notify=None, detector=None):
        self.data_dir, self.db_path, self.notify = data_dir, db_path, notify
        self.detector = detector or BlockDetector()

    def check(self, obs):
        guard_startup(self.data_dir)
        result = self.detector.observe(obs)
        if result["blocked"]:
            handle_block(result["reason"], url=obs.get("url", ""), data_dir=self.data_dir,
                         db_path=self.db_path, notify=self.notify)
            raise BlockedError(result["reason"])
        return result
