"""D-067 (owner): a URL shortener or a redirect-looking URL is NEVER benign, whatever Tier2 says. It is still queued and analysed normally (never fetched); its verdict is capped at
suspicious and it goes to manual review (Needs attention). Pure text rules; nothing is ever opened."""
import re
from urllib.parse import parse_qsl, unquote, urlparse

SHORTENER_HOSTS = {
    "bit.ly", "bitly.com", "j.mp", "tinyurl.com", "tiny.cc", "t.co", "goo.gl", "ow.ly", "is.gd", "v.gd", "buff.ly", "rebrand.ly", "rb.gy", "cutt.ly", "shorturl.at", "t.ly", "tr.im",
    "lnkd.in", "bit.do", "s.id", "adf.ly", "shorte.st", "bc.vc", "clck.ru", "cli.gs", "x.co", "u.to", "qr.ae", "trib.al", "dlvr.it", "fb.me", "amzn.to", "youtu.be", "wp.me", "ift.tt",
    "tinyurl.is", "shrtco.de", "shrtfly.com", "ouo.io", "link.tl", "soo.gd", "urlz.fr", "git.io", "snip.ly", "short.io", "bl.ink", "lnk.to", "linktr.ee", "hyperurl.co", "mcaf.ee",
}
REDIRECT_PARAMS = {"url", "u", "uri", "link", "redirect", "redirect_url", "redirect_uri", "redirecturl", "redir", "return", "return_url", "returnurl", "next", "continue", "dest", "destination",
                   "target", "goto", "go", "out", "to", "forward", "fwd", "r", "q", "ref_url", "service", "callback"}
REDIRECT_PATH = re.compile(r"/(redirect|redir|out|away|goto|jump|exit|outbound|external|click|track|r|l|url|go|link)(/|$|\.php|\.aspx?)", re.I)
URLISH = re.compile(r"^\s*(https?:)?//|://|^[a-z0-9.-]+\.[a-z]{2,}(/|$|:)", re.I)


def _registered(host):
    host = (host or "").lower().rstrip(".")
    host = host[4:] if host.startswith("www.") else host
    parts = host.split(".")
    return host, ".".join(parts[-2:]) if len(parts) >= 2 else host


def is_shortener_or_redirect(url):
    """None, or a short reason: 'shortener' / 'redirect_param' / 'redirect_path'."""
    try:
        u = urlparse((url or "").strip())
        host, base = _registered(u.hostname)
    except ValueError:
        return None
    if not host:
        return None
    if host in SHORTENER_HOSTS or base in SHORTENER_HOSTS:
        return "shortener"
    values = []
    for k, v in parse_qsl(u.query, keep_blank_values=True):
        v1 = unquote(v)
        values.append((k.lower(), v1, unquote(v1)))
    for k, v1, v2 in values:
        for v in (v1, v2):
            if "://" in v or v.strip().startswith("//"):
                return "redirect_param"
            if k in REDIRECT_PARAMS and URLISH.match(v):
                return "redirect_param"
    if u.query and REDIRECT_PATH.search(u.path or "") and any(k in REDIRECT_PARAMS for k, _a, _b in values):
        return "redirect_path"
    if re.search(r"(?i)(https?(%3a|:)(%2f|/){2})", u.path or "") or (u.fragment and "://" in unquote(u.fragment)):
        return "redirect_param"
    return None
