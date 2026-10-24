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
CUES = ("download", "dl link", "dl:", "mirror", "link:", "links:", "get it", "file:", "sample:")


def trim(url):
    """A URL without the punctuation that follows it in prose."""
    return url.rstrip(_TRAILING)


def find_urls(text):
    """Every http(s) URL of the text, trimmed, in order, without duplicates."""
    seen = []
    for url in URL_IN_TEXT.findall(text or ""):
        url = trim(url)
        if urlparse(url).hostname and url not in seen:
            seen.append(url)
    return seen


def _host_is_file_host(url):
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in FILE_HOSTS)


def pick_download_link(links, text):
    """The link that looks like THE download: a known file-sharing host, or a link written right after a cue word (download / mirror / link:). Otherwise None - the first
    link of a post is usually the victim's own site, which is not a download."""
    low = (text or "").lower()
    for url in links or []:
        if _host_is_file_host(url):
            return url
    for url in links or []:
        at = low.find(url.lower())
        if at >= 0 and any(cue in low[max(0, at - 60):at] for cue in CUES):
            return url
    return None


def clean_for_display(url):
    """A stored link shown to the owner: cut at the first comma / semicolon (values of a CSV row glued to a URL by an older extractor)."""
    return re.split(r"[,;\s]", str(url or ""), maxsplit=1)[0]
