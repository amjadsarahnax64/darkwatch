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

# Markup-level CAPTCHA/challenge markers: scripts, iframes, widget classes, image-captcha fields.
# They are matched against tags, never against post text (a post may talk about recaptcha).
_CAPTCHA_MARKUP = re.compile(
    r"<(?:script|iframe)\b[^>]*\bsrc\s*=\s*[\"']?[^\"'>]*(?:recaptcha|hcaptcha|challenges\.cloudflare\.com|/captcha)"
    r"|class\s*=\s*[\"'][^\"']*\b(?:g-recaptcha|h-captcha|cf-turnstile)\b"
    r"|<img\b[^>]*\bsrc\s*=\s*[\"']?[^\"'>]*captcha"
    r"|<input\b[^>]*\bname\s*=\s*[\"']?(?:captcha|imagestring|g-recaptcha-response|cf-turnstile-response)",
    re.I)
# Challenge / block wording. Only looked for in page chrome (title, h1/h2) or in a very short page,
# so a forum post that merely quotes these words cannot stop the system.
_CHROME_TEXT = re.compile(
    r"verify\s+(that\s+)?you\s+are\s+(a\s+)?human|are\s+you\s+a\s+robot|أثبت\s+(إنك|أنك|انك)\s+(إنسان|انسان)"
    r"|just\s+a\s+moment|checking\s+your\s+browser|ddos-guard|attention\s+required|error\s+1020|access\s+denied\s*[-:|]?\s*cloudflare"
    r"|too\s+many\s+requests|rate\s+limit(ed|\s+exceeded)"
    r"|you\s+(have\s+been|are)\s+(blocked|banned)|your\s+(account|ip(\s+address)?)\s+(has\s+been|was)\s+"
    r"(suspended|banned|blocked|disabled)|access\s+has\s+been\s+(blocked|restricted)"
    r"|تم\s+حظر(ك|\s+حسابك)|تم\s+تعليق\s+حسابك",
    re.I)
_CHALLENGE_MARKUP = re.compile(r"cf-browser-verification|cf-chl-|/cdn-cgi/challenge-platform|ddos-guard\.net", re.I)
_LOGIN_PATH = re.compile(r"/login(?:\.php)?(?:[/?#]|$)|action=login|/signin(?:[/?#]|$)", re.I)
_CHROME_TAGS = re.compile(r"<(title|h1|h2)\b[^>]*>(.*?)</\1>", re.I | re.S)
_STRIP = re.compile(r"<(script|style)\b.*?</\1>|<[^>]+>", re.I | re.S)
SHORT_PAGE_CHARS = 1500
STATUS_WINDOW = 10
STATUS_WINDOW_LIMIT = 5  # 5 of the last 10 responses were 403/429 (catches alternating 403/200)


def _chrome_text(html):
    """Title/h1/h2 text, plus the whole visible text when the page is short."""
    parts = [m.group(2) for m in _CHROME_TAGS.finditer(html)]
    visible = " ".join(_STRIP.sub(" ", html).split())
    if len(visible) <= SHORT_PAGE_CHARS:
        parts.append(visible)
    return " ".join(_STRIP.sub(" ", p) for p in parts)


class BlockedError(RuntimeError):
    """Raised at startup / before a request while BLOCKED.flag exists."""


class KillFlagError(BlockedError):
    """A data/KILL_*.flag exists: the owner stopped everything. Treated like a block by every caller (no retry)."""


def _is_login(url):
    return bool(url) and bool(_LOGIN_PATH.search(url))


class BlockDetector:
    def __init__(self, status_streak_limit=STATUS_STREAK_LIMIT):
        """status_streak_limit=0 is the strict mode used by real-site sample capture: the FIRST 403/429 blocks."""
        self.status_streak_limit = status_streak_limit
        self.reset()

    def reset(self):
        self._streak = 0
        self._recent = []

    def observe(self, obs):
        """obs = {status, url, final_url, html, logged_in}. Returns {'blocked': bool, 'reason': str|None}."""
        status = int(obs.get("status") or 0)
        html = obs.get("html") or ""
        url, final_url = obs.get("url") or "", obs.get("final_url") or obs.get("url") or ""

        denied = status in (403, 429)
        self._recent = (self._recent + [denied])[-STATUS_WINDOW:]
        if denied:
            self._streak += 1
            if self._streak > self.status_streak_limit:
                return {"blocked": True, "reason": f"repeated_http_{status}"}
            if sum(self._recent) >= STATUS_WINDOW_LIMIT:
                return {"blocked": True, "reason": f"frequent_http_{status}"}
        else:
            self._streak = 0
        if _CAPTCHA_MARKUP.search(html):
            return {"blocked": True, "reason": "captcha_or_human_check"}
        if _CHALLENGE_MARKUP.search(html) or _CHROME_TEXT.search(_chrome_text(html)):
            return {"blocked": True, "reason": "challenge_or_block_page"}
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


def kill_flag(data_dir=None):
    """Name of the first data/KILL_*.flag (file, directory or link: anything with that name), else None."""
    base = config.DATA_DIR if data_dir is None else Path(data_dir)
    hits = sorted(p.name for p in base.glob("KILL_*.flag")) if base.is_dir() else []
    return hits[0] if hits else None


def guard_all_flags(data_dir=None):
    """BLOCKED.flag or any KILL_*.flag stops the request (checked before the limiter wait AND after it)."""
    guard_startup(data_dir)
    name = kill_flag(data_dir)
    if name:
        raise KillFlagError(f"{name} exists: the owner stopped everything")


def handle_block(reason, *, url="", data_dir=None, db_path=None, notify=None, printer=print):
    """Full stop effects. Each effect is isolated so one failing cannot skip the others (flag first)."""
    notify = notify or discord_notify.send_alert
    path = flag_path(data_dir)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    message = f"BLOCK detected ({reason}) on {block_source(url)} site. All scraping stopped; delete BLOCKED.flag after checking."
    printer("=" * 70)
    printer(f"!!! BLOCK DETECTED: {reason} -- ALL ACTIVITY STOPPED (data/{FLAG_NAME}) !!!")
    printer("=" * 70)
    flag_error = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"source={block_source(url)}\nreason={reason}\ntime={stamp}\n", encoding="utf-8")
    except OSError as exc:
        flag_error = exc
        printer(f"COULD NOT WRITE {path}: {exc}")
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
        notify(discord_notify.format_block_alert(reason, block_source(url)))
    except Exception as exc:  # noqa: BLE001
        printer(f"Discord alert failed: {type(exc).__name__}")
    if flag_error is not None:
        raise flag_error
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
