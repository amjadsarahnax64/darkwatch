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

# --- detection is LINEAR on purpose (hardening L2-01): a hostile page must not be able to freeze the monitor. Tags are found with a
# bounded pattern (no backtracking across '<'), the analysed page is capped, every check works per tag. --------------------------------
MAX_ANALYSED_CHARS = 400_000
_TAG = re.compile(r"<([a-zA-Z!/][^<>]{0,1500})>")
_ATTR_SRC = re.compile(r"\bsrc\s*=\s*[\"']?([^\"'\s>]*)", re.I)
_ATTR_CLASS = re.compile(r"\bclass\s*=\s*[\"']([^\"']*)", re.I)
_ATTR_NAME = re.compile(r"\bname\s*=\s*[\"']?([^\"'\s>]*)", re.I)
_WIDGET_CLASS = re.compile(r"\b(?:g-recaptcha|h-captcha|cf-turnstile)\b", re.I)
_WIDGET_SRC = re.compile(r"recaptcha|hcaptcha|challenges\.cloudflare\.com|/captcha", re.I)
_CAPTCHA_INPUTS = ("captcha", "imagestring", "g-recaptcha-response", "cf-turnstile-response")
# Challenge / block wording. Only looked for in page chrome (title, h1/h2) or in a very short page,
# so a forum post that merely quotes these words cannot stop the system.
_CHROME_ALTS = (   # (name for the evidence record, pattern); the combined _CHROME_TEXT below is exactly these joined with "|" (a test pins the combined text)
    ("verify_human", r"verify\s+(that\s+)?you\s+are\s+(a\s+)?human"), ("are_you_a_robot", r"are\s+you\s+a\s+robot"),
    ("arabic_prove_human", r"أثبت\s+(إنك|أنك|انك)\s+(إنسان|انسان)"),
    ("just_a_moment", r"just\s+a\s+moment"), ("checking_your_browser", r"checking\s+your\s+browser"), ("ddos_guard", r"ddos-guard"),
    ("attention_required", r"attention\s+required"), ("error_1020", r"error\s+1020"), ("access_denied_cloudflare", r"access\s+denied\s*[-:|]?\s*cloudflare"),
    ("too_many_requests", r"too\s+many\s+requests"), ("rate_limit", r"rate\s+limit(ed|\s+exceeded)"),
    ("you_are_blocked", r"you\s+(have\s+been|are)\s+(blocked|banned)"),
    ("account_suspended", r"your\s+(account|ip(\s+address)?)\s+(has\s+been|was)\s+(suspended|banned|blocked|disabled)"),
    ("access_blocked", r"access\s+has\s+been\s+(blocked|restricted)"),
    ("arabic_blocked", r"تم\s+حظر(ك|\s+حسابك)"), ("arabic_suspended", r"تم\s+تعليق\s+حسابك"),
)
_CHROME_TEXT = re.compile("|".join(p for _, p in _CHROME_ALTS), re.I)
_CHALLENGE_MARKUP = ("cf-browser-verification", "cf-chl-", "/cdn-cgi/challenge-platform", "ddos-guard.net")
# A page that carries forum content (thread list rows or posts) is a normal forum page: a challenge / block page of a CDN or WAF never
# does. Everything a poster can write sits after the first of these markers (L2-02), so only the header part before it is examined.
_FORUM_MARKERS = ("post_body", "post_content", "inline_row", "thread-info", 'id="tid_', "class=\"post ", "post classic")
_LOGIN_PATH = re.compile(r"/login(?:\.php)?(?:[/?#]|$)|action=login|/signin(?:[/?#]|$)", re.I)
SHORT_PAGE_CHARS = 1500
STATUS_WINDOW = 10
STATUS_WINDOW_LIMIT = 5  # 5 of the last 10 responses were 403/429 (catches alternating 403/200)


def _scan_detail(html):
    """One linear pass (D-107: the same logic as before, but it also remembers WHAT it found, for the block evidence). Returns a dict: captcha (bool), captcha_what, chrome_items [(tag, text)],
    visible (judged text of a short page or None), marker (the challenge-markup string found or None), forum_page, forum_markers (how many forum markers the page holds)."""
    html = html[:MAX_ANALYSED_CHARS]
    low = html.lower()
    cut = min((i for i in (low.find(m) for m in _FORUM_MARKERS) if i >= 0), default=-1)
    forum_page = cut >= 0
    head = html[:cut] if forum_page else html
    captcha, captcha_what = False, None
    chrome, text_bits, in_skip = [], [], None
    last = 0
    for m in _TAG.finditer(head):
        if in_skip is None:
            text_bits.append(head[last:m.start()])
        last = m.end()
        body = m.group(1)
        name = body.split(None, 1)[0].lower().rstrip("/") if body.split() else ""
        if in_skip:
            if name == "/" + in_skip:
                in_skip = None
            continue
        if name in ("script", "style"):
            if name == "script" and not captcha:
                src = _ATTR_SRC.search(body)
                captcha = bool(src and _WIDGET_SRC.search(src.group(1)))
                captcha_what = "script_src" if captcha else captcha_what
            in_skip = name
            continue
        if name == "iframe":
            src = _ATTR_SRC.search(body)
            if bool(src and _WIDGET_SRC.search(src.group(1))):
                captcha, captcha_what = True, captcha_what or "iframe_src"
        cls = _ATTR_CLASS.search(body)
        if cls and _WIDGET_CLASS.search(cls.group(1)):
            captcha, captcha_what = True, captcha_what or "widget_class"
        if name == "img" and not forum_page:
            src = _ATTR_SRC.search(body)
            if bool(src and "captcha" in src.group(1).lower()):
                captcha, captcha_what = True, captcha_what or "img_src"
        if name == "input":
            nm = _ATTR_NAME.search(body)
            if bool(nm and nm.group(1).lower() in _CAPTCHA_INPUTS):
                captcha, captcha_what = True, captcha_what or "input_name"
        if name in ("title", "h1", "h2"):
            chrome.append((name, head[m.end():m.end() + 300].split("<", 1)[0]))
    if in_skip is None:
        text_bits.append(head[last:])
    visible = None
    if not forum_page:
        visible = " ".join(" ".join(text_bits).split())
        if len(visible) > SHORT_PAGE_CHARS:
            visible = None
    marker = None if forum_page else next((k for k in _CHALLENGE_MARKUP if k in low), None)
    all_text = "" if forum_page else " ".join(" ".join(text_bits).split())[:20000]       # D-113: the whole visible text of a non-forum page (for the closed-board markers), never of a page with posts
    return {"all_text": all_text, "captcha": captcha, "captcha_what": captcha_what, "chrome_items": chrome, "visible": visible, "marker": marker, "forum_page": forum_page,
            "forum_markers": sum(1 for m in _FORUM_MARKERS if m in low)}


def _scan(html):
    """Returns (captcha_widget, chrome_parts, challenge_marker, forum_page) for the part of the page that may be judged: the whole page, or - when it holds forum content - only what comes
    before the first forum marker (and then no text is judged at all)."""
    d = _scan_detail(html)
    parts = ([t for _, t in d["chrome_items"]] + ([d["visible"]] if d["visible"] else [])) if not d["forum_page"] else []
    return d["captcha"], parts, bool(d["marker"]), d["forum_page"]


def _clean(text):
    return "".join(c for c in str(text) if c.isprintable())


_SAFE_HEADER_NAMES = ("server", "content-type", "content-length", "retry-after", "cf-ray", "cf-mitigated", "cf-cache-status", "via", "x-cache", "age", "date", "x-served-by")
_SAFE_HEADER_PREFIXES = ("x-ddos", "x-ratelimit", "ratelimit", "x-rate-limit")


def safe_headers(headers):
    """D-111: the response headers that tell WHO answered and how (server, cf-ray, ddos-guard, retry-after, content-type, rate-limit counters) - never cookies, locations, auth or anything
    else; values are cut at 120 characters and stripped of control characters."""
    out = {}
    try:
        items = list((headers or {}).items())
    except Exception:  # noqa: BLE001
        return out
    for name, value in items:
        key = str(name).strip().lower()
        if key in ("set-cookie", "cookie", "authorization", "proxy-authorization", "location"):
            continue
        if key in _SAFE_HEADER_NAMES or key.startswith(_SAFE_HEADER_PREFIXES):
            out[key] = "".join(c for c in str(value) if c.isprintable())[:120]
    return dict(sorted(out.items())[:24])


def header_markers(headers, status):
    """Challenge / rate-limit markers in the HEADERS of an error response (status >= 400): cf-mitigated (a Cloudflare challenge), an exhausted rate-limit counter."""
    out = []
    if not isinstance(status, int) or status < 400:
        return out
    for key, value in (headers or {}).items():
        k = str(key).lower()
        if k == "cf-mitigated":
            out.append("header:cf-mitigated")
        elif k.startswith(_SAFE_HEADER_PREFIXES) and "remaining" in k and str(value).strip() == "0":
            out.append("header:ratelimit-exhausted")
    return out


def retry_after_seconds(headers, cap=None):
    """Retry-After as seconds (an integer, or an HTTP date); None when absent / unreadable. Capped at `cap` (default config.RETRY_AFTER_MAX_S)."""
    raw = str((headers or {}).get("retry-after", "")).strip()
    if not raw:
        return None
    cap = config.RETRY_AFTER_MAX_S if cap is None else cap
    try:
        seconds = float(raw)
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime
            when = parsedate_to_datetime(raw)
            seconds = (when - datetime.now(timezone.utc)).total_seconds() if when.tzinfo else (when - datetime.utcnow()).total_seconds()
        except (TypeError, ValueError):
            return None
    return max(0.0, min(float(cap), seconds))


def http_evidence(html, status, headers, obs=None):
    """D-111 evidence of ANY 4xx / 5xx document response (a block or not): status, selected headers, body length, challenge markers found in the body and the headers, a short masked excerpt
    of the visible text, sha256 of the body. No cookies, no query strings, never the page itself."""
    import hashlib
    obs = obs or {}
    html = html or ""
    d = _scan_detail(html)
    markers = []
    if d["marker"]:
        markers.append(f"markup:{d['marker']}")
    if d["captcha"]:
        markers.append(f"captcha:{d['captcha_what']}")
    judged = [t for _, t in d["chrome_items"]] + ([d["visible"]] if d["visible"] else [])
    for text in judged:
        for name, pattern in _CHROME_ALTS:
            if re.search(pattern, text, re.I):
                markers.append(f"chrome_text:{name}")
    markers += header_markers(headers, status)
    # audit M1: ONLY error-text elements (title / h1 / h2) or a SHORT bare page's text; never the navigation of a themed page (it carries the logged-in user's name) and never raw HTML
    heads = " | ".join(t.strip() for _, t in d["chrome_items"] if t.strip())
    text = heads or (d["visible"] if d["visible"] and len(d["visible"]) <= 300 else "")
    try:
        from core import pii_mask
        text = pii_mask.mask(text)
    except Exception:  # noqa: BLE001
        pass
    text = re.sub(r"(?i)\bbearer\s+[\w.\-~+/=]+|\beyJ[\w\-]{8,}\.[\w\-]{8,}\.[\w\-]*", "[token]", text)
    text = _LINK.sub("[link]", text)
    return {"kind": "http_error", "reason": f"http_{status}", "rule": f"http_{status}:" + (",".join(sorted(set(markers))) or "no_markers"), "part": "response", "status": status,
            "headers": safe_headers(headers), "markers": sorted(set(markers)), "retry_after_s": retry_after_seconds(headers), "body_len": len(html.encode("utf-8", "replace")), "page_chars": len(html),
            "forum_markers": d["forum_markers"], "excerpt": _clean(" ".join(str(text).split()))[:160], "sha256": hashlib.sha256(html.encode("utf-8", "replace")).hexdigest(),
            "path": _clean(urlparse(obs.get("final_url") or obs.get("url") or "").path)[:200], "ledger_id": obs.get("ledger_id"), "subresources": obs.get("subresources")}


_LINK = re.compile(r"(?i)\b(?:https?://|www\.|t\.me/|tg://)\S+|@\w{3,}")


def _maintenance_excerpt(html, names):
    """<= 160 characters around the first closed-board phrase; links, handles and personal data masked (the page's own links are never used)."""
    text = _scan_detail(html or "")["all_text"]
    pattern = dict(_MAINTENANCE)[names[0]]
    m = re.search(pattern, text, re.I)
    window = text[max(0, m.start() - 40):m.end() + 100] if m else text[:160]
    try:
        from core import pii_mask
        window = pii_mask.mask(window)
    except Exception:  # noqa: BLE001
        pass
    return _clean(_LINK.sub("[link]", window))[:160]


def _safe_explain(html, reason, obs):
    """explain() can never hide a block (audit H1/M1): any error inside it gives a minimal record."""
    try:
        return explain(html, reason, obs)
    except Exception as exc:  # noqa: BLE001
        return {"reason": reason, "rule": "unknown", "part": None, "excerpt": "", "explain_error": type(exc).__name__}


def explain(html, reason, obs=None):
    """D-107 block evidence: which rule matched, on which part of the page, a SHORT excerpt (<= 160 chars), and facts about the page. Never the page itself."""
    import hashlib
    obs = obs or {}
    d = _scan_detail(html or "")
    ev = {"reason": reason, "rule": reason, "part": None, "excerpt": "", "page_chars": len(html or ""), "forum_markers": d["forum_markers"], "forum_page": d["forum_page"],
          "sha256": hashlib.sha256((html or "").encode("utf-8", "replace")).hexdigest(), "status": obs.get("status"),
          "path": _clean(urlparse(obs.get("final_url") or obs.get("url") or "").path)[:200], "ledger_id": obs.get("ledger_id"), "subresources": obs.get("subresources")}
    if reason == "captcha_or_human_check":
        ev["rule"], ev["part"] = f"captcha:{d['captcha_what']}", "markup"
    elif reason == "challenge_or_block_page":
        if d["marker"]:
            low = (html or "")[:MAX_ANALYSED_CHARS].lower()
            at = low.find(d["marker"])
            ev["rule"], ev["part"] = f"markup:{d['marker']}", "markup"
            ev["excerpt"] = _clean((html or "")[max(0, at - 60):at + len(d["marker"]) + 60])[:160]
        else:
            items = [(tag, text) for tag, text in d["chrome_items"]] + ([("visible_text", d["visible"])] if d["visible"] else [])
            for part, text in items:
                m = _CHROME_TEXT.search(text)
                if m:
                    name = next((n for n, p in _CHROME_ALTS if re.search(p, m.group(0), re.I)), "unknown")
                    ev["rule"], ev["part"] = f"chrome_text:{name}", part
                    ev["excerpt"] = _clean(text[max(0, m.start() - 60):m.end() + 60])[:160]
                    break
    return ev


def _chrome_text(html):  # kept for callers/tests: the judged text of a page
    return " ".join(_scan(html)[1])


_MAINTENANCE = (("bulletin_board_closed", r"bulletin\s+board\s+is\s+currently\s+closed"), ("currently_closed", r"currently\s+closed"),
                ("under_maintenance", r"under\s+maintenance"), ("back_soon", r"be\s+back\s+soon"))


class SiteMaintenance(RuntimeError):
    """D-113: the site's OWN closed-board / maintenance page (a MyBB 'This bulletin board is currently closed' page). NOT a block and not a failure of our code: the session stops safely at the
    first one (no BLOCKED.flag), the evidence is written. Challenge or rate-limit markers always win over this (a mixed page is a block)."""


def maintenance_markers(html, status=None):
    """Names of the closed-board markers on a NON-forum page answered with 200 or 503 (text of the page, scripts and styles excluded); [] otherwise. Links in the page are never followed or used."""
    if status not in (200, 503, None):
        return []
    text = _scan_detail(html or "")["all_text"]
    return [name for name, pattern in _MAINTENANCE if re.search(pattern, text, re.I)]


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
        hm = header_markers(obs.get("headers"), status)       # D-111: a challenge / exhausted-rate-limit HEADER on an error response is a block, whatever the body says
        if hm:
            ev = _safe_explain(html, "challenge_or_block_page", obs)
            ev["rule"], ev["part"] = hm[0], "headers"
            return {"blocked": True, "reason": "challenge_or_block_page" if hm[0] == "header:cf-mitigated" else "rate_limit_headers", "evidence": ev}
        captcha, parts, marker, _forum_page = _scan(html)
        if captcha:
            return {"blocked": True, "reason": "captcha_or_human_check", "evidence": _safe_explain(html, "captcha_or_human_check", obs)}
        if marker or _CHROME_TEXT.search(" ".join(parts)):
            return {"blocked": True, "reason": "challenge_or_block_page", "evidence": _safe_explain(html, "challenge_or_block_page", obs)}
        # D-113 audit M1: the login-redirect rule runs BEFORE the maintenance branch (a login page with "under maintenance" in its footer must not hide an expired session)
        if obs.get("logged_in") and _is_login(final_url) and not _is_login(url):
            return {"blocked": True, "reason": "unexpected_login_redirect_with_valid_session"}
        maint = maintenance_markers(html, status)
        if maint:                                                      # D-113: only reached when NO challenge / rate-limit marker matched above
            ev = http_evidence(html, status, obs.get("headers"), obs)
            ev.update({"kind": "site_maintenance", "reason": "site_maintenance", "rule": "site_maintenance:" + ",".join(maint), "markers": maint, "part": "text"})
            ev["excerpt"] = _maintenance_excerpt(html, maint)
            return {"blocked": False, "reason": None, "maintenance": ev}
        return {"blocked": False, "reason": None}


def block_source(url):
    """'mock' for loopback hosts, 'real' otherwise (decided from the host)."""
    try:
        host = urlparse(url or "").hostname or ""
    except ValueError:        # a malformed URL ('http://[bad') must not stop the block handling: treat it as the real site (fail toward caution)
        return "real"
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


def guard_analysis_flags(data_dir=None):
    """The guard of the LOCAL TEXT analysis (core/llm_client, core/leak_analyzer batches). Normally identical to guard_all_flags; in analysis-only mode (core/analysis_mode) BLOCKED.flag is ignored
    here - and only here - but any KILL_*.flag still stops everything."""
    from core import analysis_mode
    if not analysis_mode.is_on():
        return guard_all_flags(data_dir)
    name = kill_flag(data_dir)
    if name:
        raise KillFlagError(f"{name} exists: the owner stopped everything")


EVIDENCE_DIR = "block_evidence"
import itertools as _it
_EVIDENCE_COUNTER = _it.count(1)
SAVE_HTML_ENV = "DARKWATCH_BLOCK_SAVE_HTML"      # the OWNER sets this to 1 to also keep the page itself (it may contain thread text); off by default


def write_evidence(evidence, html, *, data_dir=None, stamp=None, tag=""):
    """D-107: data/block_evidence/<time>-<id>.json (directory 0700, file 0600, gitignored): the matched rule, part, a short excerpt and page facts - never the page. The page itself
    only when DARKWATCH_BLOCK_SAVE_HTML=1. Returns the file name or None (never raises: a failing evidence write must not hide the block)."""
    import itertools
    import json
    import os
    import secrets
    try:
        base = (config.DATA_DIR if data_dir is None else Path(data_dir)) / EVIDENCE_DIR
        base.mkdir(parents=True, exist_ok=True)
        os.chmod(base, 0o700)
        name = f"{(stamp or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))}{('-' + tag) if tag else ''}-{os.getpid()}-{next(_EVIDENCE_COUNTER)}-{secrets.token_hex(3)}"
        record = {**{k: v for k, v in evidence.items() if not k.startswith("_")}, "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "full_html_saved": bool(html) and os.environ.get(SAVE_HTML_ENV, "") == "1"}
        fd = os.open(base / f"{name}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=1)
        if record["full_html_saved"]:
            fd = os.open(base / f"{name}.html", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
                fh.write(html)
        return f"{name}.json"
    except Exception:  # noqa: BLE001 - OSError, UnicodeEncodeError (a lone surrogate), anything: a failing evidence write must never skip BLOCKED.flag (audit H1)
        return None


def handle_block(reason, *, url="", data_dir=None, db_path=None, notify=None, printer=print, evidence=None, html=None):
    """Full stop effects. Each effect is isolated so one failing cannot skip the others (flag first)."""
    notify = notify or discord_notify.send_alert
    path = flag_path(data_dir)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rule = (evidence or {}).get("rule")
    message = f"BLOCK detected ({reason}) on {block_source(url)} site. All scraping stopped; delete BLOCKED.flag after checking." + (f" Matched: {_clean(rule)} in {_clean(evidence.get('part'))}." if rule else "")
    printer("=" * 70)
    printer(f"!!! BLOCK DETECTED: {reason} -- ALL ACTIVITY STOPPED (data/{FLAG_NAME}) !!!")
    printer("=" * 70)
    flag_error = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        import os
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"source={block_source(url)}\nreason={reason}\ntime={stamp}\n" + (f"rule={_clean(rule)}\n" if rule else ""))
        os.chmod(path, 0o600)
    except OSError as exc:
        flag_error = exc
        printer(f"COULD NOT WRITE {path}: {exc}")
    evidence_name = write_evidence(evidence, html, data_dir=data_dir) if evidence else None       # AFTER the flag: a failing evidence write can never skip the stop
    if evidence_name:
        message += f" Evidence: data/{EVIDENCE_DIR}/{evidence_name}"
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"evidence={evidence_name}\n")
        except OSError:
            pass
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

    def __init__(self, data_dir=None, db_path=None, notify=None, detector=None, expiry_probe=None):
        self.data_dir, self.db_path, self.notify = data_dir, db_path, notify
        self.detector = detector or BlockDetector()
        self.expiry_probe = expiry_probe        # D-086: callable(obs) -> bool; True only when ALL the strict session-expiry conditions hold (core/relogin.ExpiryProbe)

    def check(self, obs):
        guard_startup(self.data_dir)
        result = self.detector.observe(obs)
        if result["blocked"] and result["reason"] == "unexpected_login_redirect_with_valid_session" and self.expiry_probe is not None and self.expiry_probe(obs):
            from core.live_monitor import SessionExpired            # local import: live_monitor imports this module
            raise SessionExpired("session expired in the middle of a cycle")      # NOT a block: no BLOCKED.flag, no block alert
        if result.get("maintenance"):
            write_evidence(result["maintenance"], None, data_dir=self.data_dir, tag="maintenance")
            raise SiteMaintenance("site under maintenance: " + ",".join(result["maintenance"]["markers"]))
        if result["blocked"]:
            handle_block(result["reason"], url=obs.get("url", ""), data_dir=self.data_dir,
                         db_path=self.db_path, notify=self.notify, evidence=result.get("evidence"), html=obs.get("html"))
            raise BlockedError(result["reason"])
        return result
