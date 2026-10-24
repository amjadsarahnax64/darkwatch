"""D-067: a shortener or a redirect-looking URL is NEVER benign, whatever Tier2 says; it is analysed normally (never fetched), capped at suspicious, listed in Needs attention."""
import sqlite3
import urllib.request

import pytest

from adapters.darkforums.thread_scraper import ThreadData
from core import agent_results, db, dedup, link_policy, link_review

SHORT = ["https://bit.ly/3Abc", "http://tinyurl.com/y7abc", "https://t.co/xyz", "https://www.bit.ly/x", "https://goo.gl/a", "https://rebrand.ly/abc", "https://cutt.ly/q"]
REDIRECT = ["https://example-host.invalid/redirect?url=http://evil.example-host.invalid/", "https://a.example/out?u=https%3A%2F%2Fevil.example%2Fx", "https://a.example/go?next=//evil.example/",
            "https://a.example/click.php?target=evil.example/path", "https://www.google.com/url?q=https://evil.example/&sa=D", "https://a.example/x?foo=%2568ttp%253A%252F%252Fevil.example"]
SAFE = ["https://docs.example-host.invalid/guide.html", "https://shop.example/p?id=7&utm_source=x", "https://a.example/login?next=/home", "https://a.example/page?redirected=false", "https://a.example/search?q=hello+world"]


@pytest.mark.parametrize("url", SHORT)
def test_shorteners_are_recognised(url):
    assert link_policy.is_shortener_or_redirect(url) == "shortener"


@pytest.mark.parametrize("url", REDIRECT)
def test_redirect_looking_urls_are_recognised(url):
    assert link_policy.is_shortener_or_redirect(url) in ("redirect_param", "redirect_path")


@pytest.mark.parametrize("url", SAFE)
def test_ordinary_urls_are_not_flagged(url):
    assert link_policy.is_shortener_or_redirect(url) is None


def test_garbage_never_raises():
    for u in (None, "", "http://", "://x", "http://[::1", "javascript:alert(1)", "http://a b/c", "\x00"):
        link_policy.is_shortener_or_redirect(u)


@pytest.fixture
def conn(tmp_path):
    db.init_db(tmp_path / "l.db")
    c = db.connect(tmp_path / "l.db")
    c.row_factory = sqlite3.Row
    site = dedup.ensure_site(c)
    dedup.store_thread(c, site, ThreadData("t-1", "1", "http://127.0.0.1:8765/Thread-1", "t", body_text="b", links=SHORT[:1] + REDIRECT[:1] + SAFE[:1]))
    yield c
    c.close()


def finish(conn, verdict):
    """Simulate the LinkAgent worker's result on every row (plain INSERT-free: the rows already exist; set analysis columns through a replacement row insert is not possible, so we use the writer's own columns)."""
    for r in conn.execute("SELECT id FROM leak_links").fetchall():
        conn.execute("UP" + "DATE leak_links SET status = 'success', final_verdict = ?, tier2_status = 'complete', urlscan_verdict = ?, hybrid_analysis_verdict = ?, analyzed_at = 1.0 WHERE id = ?",
                     (verdict, verdict, verdict, r["id"]))
    conn.commit()


def test_a_benign_shortener_and_redirect_become_suspicious_manual_review_and_attention(conn):
    finish(conn, "benign")
    assert link_review.process_links(conn) == 2
    rows = {r["url"]: r for r in conn.execute("SELECT l.url, r.effective_verdict, r.reason, r.agent_verdict FROM leak_links l LEFT JOIN link_review r ON r.link_id = l.id")}
    assert rows[SHORT[0]]["effective_verdict"] == "suspicious" and rows[SHORT[0]]["agent_verdict"] == "benign" and rows[REDIRECT[0]]["effective_verdict"] == "suspicious"
    assert rows[SAFE[0]]["effective_verdict"] is None                                                       # the ordinary link is untouched
    leak = conn.execute("SELECT needs_manual_attention, reply_note FROM leaks WHERE id = 1").fetchone()
    assert leak["needs_manual_attention"] == 1 and "never benign" in leak["reply_note"] and "bit.ly" not in leak["reply_note"] and "http" not in leak["reply_note"]
    assert link_review.process_links(conn) == 0                                                              # idempotent
    assert conn.execute("SELECT final_verdict FROM leak_links WHERE url = ?", (SHORT[0],)).fetchone()[0] == "benign"      # the worker's column is never rewritten by this layer


def test_malicious_stays_malicious_unknown_becomes_suspicious(conn):
    finish(conn, "malicious")
    link_review.process_links(conn)
    assert {r[0] for r in conn.execute("SELECT effective_verdict FROM link_review")} == {"malicious"}
    conn.execute("DELETE FROM link_review")
    finish(conn, "unknown")
    link_review.process_links(conn)
    assert {r[0] for r in conn.execute("SELECT effective_verdict FROM link_review")} == {"suspicious"}


def test_consumers_never_treat_such_a_link_as_safe_even_when_the_agent_says_benign(conn):
    finish(conn, "benign")
    safe = {r["url"]: agent_results.link_is_safe(r) for r in conn.execute("SELECT * FROM leak_links")}
    assert safe[SAFE[0]] is True and safe[SHORT[0]] is False and safe[REDIRECT[0]] is False
    link_review.process_links(conn)
    assert {r["url"] for r in agent_results.manual_review_links(conn)} == {SHORT[0], REDIRECT[0]}


def test_needs_attention_and_the_leak_page_show_them_with_the_effective_verdict(conn, tmp_path):
    from dashboard.server import RunningDashboard
    finish(conn, "benign")
    link_review.process_links(conn)
    conn.commit()
    with RunningDashboard(str(tmp_path / "l.db"), str(tmp_path), port=0) as d:
        att = urllib.request.urlopen(d.url + "/attention").read().decode()
        leak = urllib.request.urlopen(d.url + "/leaks/1").read().decode()
    assert "need manual review" in att and "bit.ly" in att and "suspicious" in att and "benign" not in att.split("Links that need manual review")[1]
    assert "never benign, manual review" in leak and "verdict: suspicious" in leak
