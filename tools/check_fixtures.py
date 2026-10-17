"""Owner parser check (P6.M1): run the real parsers on the sanitised real pages and print COUNTS and FIELD NAMES
only (no page text, no titles). Offline: no network.

usage: .venv/bin/python tools/check_fixtures.py
"""
import sys
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums.list_scraper import parse_list_page  # noqa: E402
from adapters.darkforums.thread_scraper import parse_thread_page  # noqa: E402

REAL = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "real_html"
BASE = "https://darkforums.as/"


def main():
    now = datetime.now()
    listing = REAL / "list_page.html"
    if not listing.is_file():
        print("fixtures not found:", REAL)
        return 1
    page = parse_list_page(listing.read_text(encoding="utf-8"), BASE + "Forum-Databases", now)
    first = page.threads[0] if page.threads else None
    print(f"list_page.html: threads={len(page.threads)} errors={len(page.errors)} current_page={page.current_page} "
          f"total_pages_present={page.total_pages is not None}")
    if first:
        print("  thread fields:", ", ".join(f for f in vars(first)))
        print("  filled in thread 1:", ", ".join(f for f, v in vars(first).items() if v not in (None, "")))
        print("  threads with parsed start date:", sum(1 for t in page.threads if t.started_at))
    status = 0 if len(page.threads) == 20 and not page.errors else 1
    for name in ("thread_leak_unlock.html", "thread_before_reply.html"):
        path = REAL / name
        if not path.is_file():
            continue
        html = path.read_text(encoding="utf-8")
        thread = parse_thread_page(html, BASE + "Thread-x", now)
        soup = BeautifulSoup(html, "html.parser")
        print(f"{name}: posts={len(soup.select('div.post.classic'))} images={len(thread.images)} "
              f"code_blocks={len(soup.select('div.post.classic .post_body .codeblock'))} links={len(thread.links)} "
              f"hidden_content_status={thread.hidden_content_status}")
        print("  filled fields:", ", ".join(f for f, v in vars(thread).items() if v not in (None, "", [])))
        if name == "thread_leak_unlock.html":
            status |= 0 if (len(soup.select("div.post.classic")), len(thread.images)) == (1, 1) else 1
    print("RESULT:", "OK" if status == 0 else "MISMATCH with the expected counts")
    return status


if __name__ == "__main__":
    sys.exit(main())
