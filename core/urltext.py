"""URLs found in post TEXT (D-094): extraction that stops where a URL really ends, and the choice of which link is "the download link" (display only: a link is never opened).
Pure functions, no I/O."""
import re
from urllib.parse import urlparse

# a URL ends at whitespace, quotes, angle brackets, brackets, a comma or a semicolon (CSV rows glue values together: "...jpg,,,2018-09-27")
URL_IN_TEXT = re.compile(r"https?://[^\s<>\"'`,;)\]\}]+", re.I)
_TRAILING = ".:!?*"

FILE_HOSTS = ("mega.nz", "mega.co.nz", "mediafire.com", "gofile.io", "pixeldrain.com", "anonfiles.com", "bayfiles.com", "drive.google.com", "docs.google.com", "dropbox.com",
              "sendspace.com", "1fichier.com", "wetransfer.com", "we.tl", "filedropper.com", "workupload.com", "send.cm", "files.fm", "krakenfiles.com", "zippyshare.com",
              "uploadhaven.com", "transfer.sh", "file.io", "catbox.moe", "anonymfile.com", "ufile.io", "dosya.co", "nitroflare.com", "rapidgator.net", "uploaded.net",
              "icedrive.net", "terabox.com", "4shared.com", "mixdrop.co", "gofile.me", "buzzheavier.com", "temp.sh", "limewire.com")
_LABEL_CUE = re.compile(r"\b(?:download|dl|mirror|link|links)\b")
CUES = ("download", "dl link", "dl:", "mirror", "link:", "links:", "get it", "file:", "sample:")


def trim(url):
    """A URL without the punctuation that follows it in prose."""
    return url.rstrip(_TRAILING)


def find_urls(text):
    """Every http(s) URL of the text, trimmed, in order, without duplicates."""
    seen, found = [], set()
    for url in URL_IN_TEXT.findall(text or ""):
        url = trim(url)
        if url not in found and _hostname(url):       # a set, not a list scan: 60,000 URLs in one post must stay linear (audit P3-L1)
            found.add(url)
            seen.append(url)
    return seen


def safe_urljoin(base, ref):
    """urljoin that never raises on a hostile href (`http://[`, `//[::1` ...): None when it cannot be read (audit P3-H1)."""
    from urllib.parse import urljoin
    try:
        joined = urljoin(base, ref)
        urlparse(joined)
        return joined
    except ValueError:
        return None


def _hostname(url):
    """The host of a URL, or None for anything urlparse cannot read (a hostile "http://[" must never crash a scraper, audit H1)."""
    try:
        return urlparse(url).hostname
    except ValueError:
        return None


def _suspicious(url):
    """Backslashes and userinfo make browsers and parsers disagree about the host (audit M3): such a URL is never chosen as THE download."""
    try:
        return "\\" in url or "@" in urlparse(url).netloc
    except ValueError:
        return True


def _host_is_file_host(url):
    host = (_hostname(url) or "").lower()
    return any(host == h or host.endswith("." + h) for h in FILE_HOSTS)


def pick_download_link(links, text, labels=None):
    """The link that looks like THE download: a known file-sharing host, or a link written right after a cue word (download / mirror / link:). Otherwise None - the first
    link of a post is usually the victim's own site, which is not a download."""
    low = (text or "").lower()
    links = [u for u in (links or [])[:200] if isinstance(u, str) and not _suspicious(u)]          # only the first 200 links are considered (bounded work on a hostile post)
    for url in links:
        if _host_is_file_host(url):
            return url
    for url in links:                        # an anchor whose own text says "download" / "mirror" / "dl" / "link" as a WORD (audit P3-M1: "Middle East Bank" is not a cue)
        if _LABEL_CUE.search(str((labels or {}).get(url, "")).lower()):
            return url
    for url in links:
        at = low.find(url.lower())
        if at >= 0 and any(cue in low[max(0, at - 60):at] for cue in CUES):
            return url
    return None


def clean_for_display(url):
    """A stored link shown to the owner: cut at the first comma / semicolon (values of a CSV row glued to a URL by an older extractor)."""
    return re.split(r"[,;\s]", str(url or ""), maxsplit=1)[0]
