"""List page parser/scraper (read-only). Selectors come from the REAL captured page structure:
tr.inline_row, span[id^=tid_] (thread id + link), span.rf_tprefix, span.author, span.pages /
a.pagination_last / span.pagination_current. One page per call; a bad row never stops the batch."""
import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from adapters.darkforums.dates import parse_forum_datetime
from core import fetch


@dataclass
class ThreadRow:
    source_post_id: str  # "t-<tid>"
    tid: str
    url: str
    title: str
    prefix: str = ""
    author: str = ""
    author_url: str = ""
    replies: int | None = None
    views: int | None = None
    started_text: str = ""
    started_at: str | None = None
    author_id: int | None = None      # D-109: numeric account id when the author link carries one (`User-<digits>` or `uid=<digits>`); None = unknown


@dataclass
class ListPage:
    threads: list = field(default_factory=list)
    errors: list = field(default_factory=list)  # (row index, error class) - the batch continues
    current_page: int = 1
    total_pages: int | None = None


def _int(text):
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else None


MAX_TITLE, MAX_URL = 300, 2000
_TID = re.compile(r"\d{1,12}")
_THREAD_PATH = re.compile(r"/(?:Thread-[^/?#]+|showthread\.php)$")


def _thread_url(href, page_url):
    """The thread link of a row, or ValueError. Hostile rows must never make the program fetch something it did not choose (L2-03/L2-04):
    same host and scheme as the list page, a thread-shaped path, no action= query, no whitespace/control characters."""
    url = urljoin(page_url, href)
    parsed, base = urlparse(url), urlparse(page_url)
    if len(url) > MAX_URL or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        raise ValueError("thread link malformed")
    if parsed.scheme != base.scheme or parsed.hostname != base.hostname or parsed.port != base.port or parsed.username or parsed.password:
        raise ValueError("thread link points to another host")
    if not _THREAD_PATH.search(parsed.path) or "action" in parse_qs(parsed.query):
        raise ValueError("thread link is not a thread URL")
    return url


_AUTHOR_ID = re.compile(r"(?:/User-|[?&]uid=)(\d{1,12})(?:[/?#&]|$)")


def _author_id(url):
    match = _AUTHOR_ID.search(url or "")
    return int(match.group(1)) if match else None


def _parse_row(row, page_url, now):
    marker = row.select_one("span[id^=tid_]")
    link = marker.select_one("a[href]") if marker else None
    if not marker or not link:
        raise ValueError("row without thread marker/link")
    tid = marker["id"].split("_", 1)[1]
    if not _TID.fullmatch(tid):
        raise ValueError("thread id is not a plain number")
    thread_url = _thread_url(link["href"], page_url)
    prefix = row.select_one(".rf_tprefix")
    author = row.select_one("span.author a")
    cells = row.find_all("td", recursive=False)
    started = row.select_one(".forum-display__thread-date")
    started_text = " ".join(started.get_text(" ", strip=True).split()) if started else ""
    started_dt = parse_forum_datetime(started_text.replace(" ,", ","), now)
    return ThreadRow(
        source_post_id=f"t-{tid}", tid=tid, url=thread_url,
        title=link.get_text(" ", strip=True)[:MAX_TITLE], prefix=prefix.get_text(strip=True) if prefix else "",
        author=author.get_text(" ", strip=True) if author else "",
        author_url=urljoin(page_url, author["href"]) if author else "",
        replies=_int(cells[2].get_text()) if len(cells) > 2 else None,
        views=_int(cells[3].get_text()) if len(cells) > 3 else None,
        started_text=started_text, started_at=started_dt.isoformat(sep=" ") if started_dt else None,
        author_id=_author_id(urljoin(page_url, author["href"])) if author else None)


def _page_numbers(soup):
    current = soup.select_one(".pagination_current")
    total = None
    pages = soup.select_one("span.pages")
    if pages and re.search(r"\((\d+)\)", pages.get_text()):
        total = int(re.search(r"\((\d+)\)", pages.get_text()).group(1))
    last = soup.select_one("a.pagination_last")
    if total is None and last:
        total = _int(parse_qs(urlparse(last["href"]).query).get("page", [""])[0])
    return (_int(current.get_text()) if current else 1) or 1, total


def parse_list_page(html, page_url, now=None):
    """Parse one list page. Never raises for a bad row: it is recorded in .errors and skipped."""
    now = now or datetime.now()
    soup = BeautifulSoup(html, "html.parser")
    result = ListPage()
    result.current_page, result.total_pages = _page_numbers(soup)
    for index, row in enumerate(soup.select("tr.inline_row")):
        try:
            result.threads.append(_parse_row(row, page_url, now))
        except Exception as exc:  # noqa: BLE001 - one bad row must not stop the batch
            result.errors.append((index, type(exc).__name__))
    return result


def scrape_list_page(url, *, session=None, session_path=None, data_dir=None, monitor=None, logged_in=False):
    """Fetch (GET only, through the full safety chain) and parse one list page."""
    page = fetch.fetch_page(url, session=session, session_path=session_path, data_dir=data_dir, monitor=monitor,
                            logged_in=logged_in)
    return parse_list_page(page.html, page.final_url)
