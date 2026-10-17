"""Sanitise captured real HTML before it may be committed (tests/fixtures/real_html/).

Removes csrf / my_post_key style tokens, the member's username, inline script bodies, email
addresses and IPs; replaces long text nodes (post bodies) and thread-link texts (titles) with
placeholders; rewrites hrefs/srcs that point to other hosts. The DOM structure is kept so parsers
can be written against it. leftover_secrets() is the final scan: it must return [] before commit.
"""
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Comment, NavigableString

TOKEN_NAME = re.compile(r"key|token|csrf|nonce|sid|auth", re.I)
THREAD_HREF = re.compile(r"Thread-|showthread|tid=|/thread", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
LONG_TEXT = 40


def sanitize(html, *, username="", own_host=None, extra_secrets=()):
    soup = BeautifulSoup(html, "html.parser")
    secrets = [x for x in (username, *extra_secrets) if x]
    for tag in soup.find_all("input"):
        if tag.get("type", "").lower() == "hidden" and TOKEN_NAME.search(tag.get("name", "")):
            secrets.append(tag.get("value", ""))
            tag["value"] = "REDACTED"
    for tag in soup.find_all("meta"):
        if TOKEN_NAME.search(tag.get("name", "") + tag.get("property", "")) and tag.get("content"):
            secrets.append(tag["content"])
            tag["content"] = "REDACTED"
    for script in soup.find_all("script"):
        if not script.get("src"):
            script.string = "/* removed */"
    for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()
    counter = 0
    for tag in soup.find_all(["a", "img", "iframe", "script", "link", "form"]):
        for attr in ("href", "src", "action"):
            value = tag.get(attr)
            host = urlparse(value).hostname if value else None
            if host and own_host and host != own_host:
                counter += 1
                tag[attr] = f"https://external.invalid/{counter}"
    for n, anchor in enumerate(soup.find_all("a", href=THREAD_HREF), 1):
        anchor.string = f"Thread title {n}"
    for node in list(soup.find_all(string=True)):
        if isinstance(node, NavigableString) and not isinstance(node, Comment) and node.parent.name not in ("script", "style"):
            text = str(node)
            if len(text.strip()) > LONG_TEXT:
                node.replace_with(f"placeholder text ({len(text.strip())} chars)")
    out = str(soup)
    out = EMAIL.sub("user@example.invalid", out)
    out = IPV4.sub("0.0.0.0", out)
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        out = re.sub(re.escape(secret), "member" if secret == username else "REDACTED", out, flags=re.I)
    return out


def leftover_secrets(html, secrets):
    """Return the secrets (as labels, never values) still present in html."""
    low = html.lower()
    return [f"secret#{i}" for i, s in enumerate(secrets) if s and s.lower() in low]
