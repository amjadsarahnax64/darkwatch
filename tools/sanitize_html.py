"""Sanitise captured real HTML before it may be reviewed/committed (tests/fixtures/real_html/).

Policy (owner, 2026-10-17): keep ONLY the structure parsers need: tag names, class/id/name/type...
attribute names and structural attribute values. Everything that can carry real content is replaced:
  * text nodes: kept only when every word is generic UI/calendar vocabulary (digits masked with 7);
    pure numbers are masked; anything else becomes a placeholder (titles, bodies, authors, companies)
  * attribute values (title, alt, aria-*, data-*, value, content, on*...) -> REDACTED
  * tokens (my_post_key, csrf...), usernames, emails, IPs, inline scripts, comments -> removed
  * URLs: letter-words kept only if structural (query keys, extensions, fixed vocabulary); numbers mapped to fake numbers of the same length (consistent across
    the files of one capture); links to other hosts -> https://external.invalid/N
SanitizeReport counts what was replaced (never the replaced values). leftover_secrets() is the final scan.
"""
import re
from collections import Counter
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Comment, NavigableString

TOKEN_NAME = re.compile(r"key|token|csrf|nonce|sid|auth", re.I)
THREAD_HREF = re.compile(r"Thread-|showthread|tid=|/thread", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
LONG_TEXT = 40
WORD = re.compile(r"[^\W\d_]+")
DIGITS = re.compile(r"\d+")

UI_VOCAB = {w.lower() for w in """
pages page next last first previous prev reply replies views view threads thread posts post login logout log out in
register username password remember me search quote report joined subject author forum forums home members member
help submit sticky locked closed new rating votes vote likes like by to of and or the a in on at from user guest
profile private message pm messages contact us terms rules navigation main menu top bottom go jump quick reply
download databases database leaks tags tag sort order desc asc reset advanced close open mark read all rss
today yesterday ago minute minutes hour hours day days week weeks month months year years am pm utc gmt edited
jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july august september
october november december mon tue wed thu fri sat sun monday tuesday wednesday thursday friday saturday sunday
""".split()}
KEEP_ATTRS = {"class", "id", "name", "type", "rel", "method", "role", "charset", "lang", "dir", "colspan", "rowspan",
              "for", "tabindex", "target", "width", "height", "maxlength", "checked", "selected", "disabled",
              "readonly", "required", "multiple", "size", "cols", "rows", "media", "http-equiv", "itemprop",
              "itemtype", "itemscope", "async", "defer", "crossorigin", "integrity", "autocomplete"}
URL_ATTRS = {"href", "src", "action"}
URL_KEEP_ALWAYS = {"php", "html", "htm", "css", "js", "png", "jpg", "jpeg", "gif", "svg", "ico", "webp", "json",
                   "action", "tid", "pid", "uid", "fid", "page", "mode", "sortby", "order", "do", "login", "logout",
                   "member", "showthread", "forumdisplay", "usercp", "search", "newreply", "newthread", "thread",
                   "forum", "user", "post", "profile", "archive", "misc", "captcha", "register", "index", "style",
                   "images", "image", "assets", "static", "inc", "jscripts", "cache", "themes", "lang", "https", "http",
                   "www", "com", "net", "org", "io", "as", "cdn", "min", "ver", "v", "databases", "database", "darkforums",
                   "forumdisplay", "newpost", "lastpost", "whoposted", "prefix", "datecut", "rows", "id", "finduser",
                   "replyto", "reputation", "send", "private", "admin", "usercp", "awards", "newthread", "pid", "uid"}


class NumberMapper:
    """Real number -> fake number of the same length, consistent across all files of one capture."""

    def __init__(self):
        self.map, self.counters = {}, Counter()

    def fake(self, digits):
        if len(digits) <= 2:
            return digits
        if digits not in self.map:
            length = len(digits)
            n = self.counters[length]
            self.counters[length] += 1
            self.map[digits] = str(10 ** (length - 1) + n)[-length:]
        return self.map[digits]

    def apply(self, text):
        return DIGITS.sub(lambda m: self.fake(m.group(0)), text)


class SanitizeReport:
    def __init__(self):
        self.c = Counter()
        self.kept_ui_words, self.kept_url_words, self.script_hosts = set(), set(), set()

    def lines(self, name):
        out = [f"== {name}"] + [f"  {k}: {v}" for k, v in sorted(self.c.items())]
        out.append("  kept UI/calendar words: " + ", ".join(sorted(self.kept_ui_words)))
        out.append("  kept URL words: " + ", ".join(sorted(self.kept_url_words)))
        out.append("  script/link hosts kept: " + ", ".join(sorted(self.script_hosts)))
        return out


def _mask_digits(text):
    """Digit runs of 3+ become 7s (real-looking numbers); 1-2 digits (page numbers, hours) are kept."""
    return re.sub(r"\d{3,}", lambda m: "7" * len(m.group(0)), text)


def _text_rule(text, mapper, report):
    stripped = text.strip()
    if not stripped:
        return text
    words = [w.lower() for w in WORD.findall(stripped)]
    if not words:  # pure numbers / punctuation (counts, page numbers, dates in numeric form)
        report.c["text nodes: numeric masked"] += 1
        return _mask_digits(text)
    if all(w in UI_VOCAB for w in words):
        report.kept_ui_words.update(words)
        report.c["text nodes: generic UI/calendar kept (digits masked)"] += 1
        return _mask_digits(text)
    report.c["text nodes: replaced by placeholder"] += 1
    return f"placeholder text ({len(stripped)} chars)" if len(stripped) > LONG_TEXT else "placeholder"


def _clean_slugs(path):
    """Thread-<slug> / User-<name> style segments: keep the first word (and the section name), mask the rest."""
    out = []
    for seg in path.split("/"):
        if "-" in seg and not seg.startswith("http"):
            head, *rest = seg.split("-")
            if head.lower() == "user":
                seg = head + "-x"
            else:
                seg = "-".join([head] + [r if r.lower() in ("database", "databases") else "x" for r in rest])
        out.append(seg)
    return "/".join(out)


def parsed_scheme(value):
    return urlparse(value).scheme or "https"


def _clean_url(value, own_host, mapper, report, external_ok, counter):
    host = urlparse(value).hostname if value else None
    if host and own_host and host != own_host:
        if external_ok:
            report.script_hosts.add(host)
            return f"{parsed_scheme(value)}://{host}/x"
        counter[0] += 1
        report.c["URLs to other hosts replaced"] += 1
        return f"https://external.invalid/{counter[0]}"

    parsed = urlparse(value)
    path_end = len(value.split("?", 1)[0].split("#", 1)[0])
    value = _clean_slugs(value[:path_end]) + value[path_end:]
    path_end = len(value.split("?", 1)[0].split("#", 1)[0])

    def word(m):
        w = m.group(0)
        if w.lower() in URL_KEEP_ALWAYS or m.end() < len(value) and value[m.end()] == "=":  # structural word or query key
            report.kept_url_words.add(w.lower())
            return w
        report.c["URL words replaced"] += 1
        return "x"
    return mapper.apply(WORD.sub(word, value))


def sanitize(html, *, username="", own_host=None, extra_secrets=(), mapper=None, report=None):
    mapper, report = mapper or NumberMapper(), report or SanitizeReport()
    soup = BeautifulSoup(html, "html.parser")
    secrets = [x for x in (username, *extra_secrets) if x]
    for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()
        report.c["comments removed"] += 1
    for script in soup.find_all("script"):
        if not script.get("src") and script.string:
            script.string = "/* removed */"
            report.c["inline script bodies removed"] += 1
    counter = [0]
    for tag in soup.find_all(True):
        is_hidden_token = tag.name == "input" and tag.get("type", "").lower() == "hidden" and TOKEN_NAME.search(tag.get("name", ""))
        for attr in list(tag.attrs):
            value = tag.attrs[attr]
            if not isinstance(value, str):  # class lists
                value = " ".join(value)
                tag.attrs[attr] = value
            low = attr.lower()
            if low in URL_ATTRS:
                external_ok = tag.name in ("script", "link")
                tag.attrs[attr] = _clean_url(value, own_host, mapper, report, external_ok, counter)
            elif low in ("class", "id", "for", "name"):
                if low == "name" and TOKEN_NAME.search(value):
                    pass
                tag.attrs[attr] = mapper.apply(value)
            elif low == "value" and tag.name == "input":
                if is_hidden_token or tag.get("type", "").lower() not in ("checkbox", "radio", "submit", "button"):
                    if is_hidden_token and value:
                        secrets.append(value)
                    tag.attrs[attr] = "REDACTED"
                    report.c["input values redacted"] += 1
            elif low == "style":
                tag.attrs[attr] = re.sub(r"\d", "7", re.sub(r"url\([^)]*\)", "url(x)", value))
                report.c["style attributes masked"] += 1
            elif low in KEEP_ATTRS:
                continue
            elif low == "content" and tag.name == "meta" and tag.get("name", tag.get("http-equiv", "")).lower() in ("viewport", "robots", "content-type"):
                continue
            else:
                if tag.name == "meta" and TOKEN_NAME.search(tag.get("name", "") + tag.get("property", "")) and value:
                    secrets.append(value)
                tag.attrs[attr] = "REDACTED"
                report.c["other attribute values redacted"] += 1
    for node in list(soup.find_all(string=True)):
        if isinstance(node, NavigableString) and node.parent.name not in ("script", "style"):
            new = _text_rule(str(node), mapper, report)
            if new != str(node):
                node.replace_with(new)
    out = str(soup)
    for pattern, repl, label in ((EMAIL, "user@example.invalid", "emails"), (IPV4, "0.0.0.0", "IPs")):
        out, n = pattern.subn(repl, out)
        report.c[f"{label} removed"] += n
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        out, n = re.subn(re.escape(secret), "member" if secret == username else "REDACTED", out, flags=re.I)
        report.c["secret/username occurrences removed"] += n
    return out


def leftover_secrets(html, secrets):
    """Return labels (never values) of the secrets still present in html."""
    low = html.lower()
    return [f"secret#{i}" for i, s in enumerate(secrets) if s and s.lower() in low]
