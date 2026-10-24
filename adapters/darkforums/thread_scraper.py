"""Thread page parser/scraper: VISIBLE fields only (read-only). Selectors come from the real captured
page: div.post.classic (id post_<pid>), .post_user-profile a, .post_date, .post_body / .post_content,
.thread-info__name, form[action*=newreply.php?tid=...]. Links found in a post are only RECORDED as text
(never opened, never fetched) and images only as URLs (never downloaded)."""
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from adapters.darkforums import selectors
from adapters.darkforums.dates import parse_forum_datetime
from core import fetch

from core.urltext import URL_IN_TEXT, _hostname, find_urls, pick_download_link, safe_urljoin  # noqa: E402,F401 - one extractor for visible and hidden text (D-094)


@dataclass
class ThreadData:
    source_post_id: str
    tid: str
    url: str
    title: str
    prefix: str = ""
    author: str = ""
    author_url: str = ""
    posted_text: str = ""
    posted_at: str | None = None
    body_text: str = ""
    images: list = field(default_factory=list)  # URLs only, never downloaded
    links: list = field(default_factory=list)  # URLs only, never opened (quarantined)
    download_link: str | None = None  # the link that looks like THE download (file host / cue word), else None; recorded only, never opened
    hidden_content_status: str = "pending"
    views: int | None = None
    replies: int | None = None


def _tid(soup, url):
    form = soup.find("form", action=re.compile(r"newreply\.php"))
    if form:
        tid = parse_qs(urlparse(form["action"]).query).get("tid", [""])[0]
        if tid:
            return tid
        field_tid = form.find("input", {"name": "tid"})
        if field_tid and field_tid.get("value"):
            return field_tid["value"]
    return parse_qs(urlparse(url).query).get("tid", [""])[0]


def _external_links(body, base_url):
    own = _hostname(base_url)
    seen = []
    for anchor in body.find_all("a", href=True):
        href = safe_urljoin(base_url, anchor["href"])         # a hostile href (`http://[`) is skipped, never an exception that hides the whole thread (audit P3-H1)
        if href and urlparse(href).scheme in ("http", "https") and href not in seen:
            seen.append(href)
    for url in find_urls(body.get_text(" ")):
        if url not in seen:
            seen.append(url)
    return [u for u in seen if _hostname(u) != own or "attachment" in u.lower()]


def _hidden_status(post, sel):
    """pending = hidden content may exist (fail toward caution). The real placeholder markup has not been
    seen on any captured page, so detection is configurable (selectors.hidden_content_css) and empty by
    default; with markers configured and none found the post is not_applicable."""
    css = sel.get("hidden_content_css") or []
    if not css:
        return "pending"
    return "pending" if any(post.select_one(c) for c in css) else "not_applicable"


def parse_thread_page(html, url, now=None, sel=None):
    """Parse the first post of a thread page. Raises ValueError when the page has no post."""
    now = now or datetime.now()
    sel = sel or selectors.load()
    soup = BeautifulSoup(html, "html.parser")
    post = soup.select_one("div.post.classic")
    body = post.select_one(".post_body") if post else None
    if not post or not body:
        raise ValueError("no post found on the page")
    tid = _tid(soup, url)
    title_box = soup.select_one(".thread-info__name")
    prefix = title_box.select_one(".rf_tprefix") if title_box else None
    title = title_box.get_text(" ", strip=True) if title_box else (soup.title.get_text(strip=True) if soup.title else "")
    if prefix and title.startswith(prefix.get_text(strip=True)):
        title = title[len(prefix.get_text(strip=True)):].strip()
    author = post.select_one(".post_user-profile a")
    date_span = post.select_one(".post_date span[title]") or post.select_one(".post_date")
    posted_text = ""
    if date_span:
        posted_text = date_span.get("title") if date_span.get("title") and parse_forum_datetime(date_span.get("title"), now) \
            else " ".join(date_span.get_text(" ", strip=True).split())
    posted = parse_forum_datetime(posted_text, now)
    images = [j for j in (safe_urljoin(url, i["src"]) for i in body.select("img[src]") if "smilie" not in " ".join(i.get("class") or [])) if j]
    links = _external_links(body, url)
    labels = {}
    for a in body.find_all("a", href=True):
        joined = safe_urljoin(url, a["href"])
        if joined and a.get_text(" ", strip=True) and joined not in labels:       # the first non-empty label of a link wins (audit P3-L2)
            labels[joined] = a.get_text(" ", strip=True)
    return ThreadData(
        source_post_id=f"t-{tid}", tid=tid, url=url, title=title, prefix=prefix.get_text(strip=True) if prefix else "",
        author=author.get_text(" ", strip=True) if author else "",
        author_url=(safe_urljoin(url, author["href"]) or "") if author else "",
        posted_text=posted_text, posted_at=posted.isoformat(sep=" ") if posted else None,
        body_text="\n".join(line.strip() for line in body.get_text("\n").splitlines() if line.strip()),
        images=images, links=links, download_link=pick_download_link(links, body.get_text(" "), labels),
        hidden_content_status=_hidden_status(post, sel))


def scrape_thread(url, *, session=None, session_path=None, data_dir=None, monitor=None, logged_in=True):
    """Fetch (GET only, through the full safety chain) and parse one thread page."""
    page = fetch.fetch_page(url, session=session, session_path=session_path, data_dir=data_dir, monitor=monitor,
                            logged_in=logged_in)
    return parse_thread_page(page.html, page.final_url)
