"""Duplicate detection and the INSERT-ONLY storage of scraped threads.

raw_leaks is written with INSERT OR IGNORE and cursor.rowcount decides (owner rule, race-safe for Backfill
and Live Monitor running together): rowcount 0 = already stored. The raw scraped columns are never updated.
"""
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from core import agent_db, checkpoints
from core.normalize import normalize_text


@dataclass
class StoreResult:
    status: str  # 'new' | 'duplicate'
    source_post_id: str
    raw_id: int | None = None
    leak_id: int | None = None
    content_duplicate_of: int | None = None  # raw_leaks.id with the same content under another post id
    link_errors: int = 0


def content_hash(title, body):
    return hashlib.sha256((normalize_text(title) + "\n" + normalize_text(body)).encode("utf-8")).hexdigest()


def ensure_site(conn, name="darkforums", base_url=""):
    row = conn.execute("SELECT id FROM sites WHERE name = ?", (name,)).fetchone()
    if row:
        return row[0]
    with conn:
        return conn.execute("INSERT INTO sites (name, base_url, requires_login) VALUES (?,?,1)", (name, base_url)).lastrowid


def _enqueue_links(conn, leak_id, links):
    errors = 0
    for url in agent_db.unique_urls(links):  # one bad link never stops the thread; a duplicate in the same post is queued once
        try:
            agent_db.enqueue_link(conn, leak_id, "visible", url)
        except Exception:  # noqa: BLE001
            errors += 1
    return errors


def _links_marker(leak_id, found_in):
    return f"links_done:{found_in}:{leak_id}"


def reconcile_links(conn, limit=500):
    """L4-02: links are enqueued AFTER the leak commit, one commit per link (the LinkAgent's own writer), so a kill in between used to
    lose the rest for good (the thread is known and is never fetched again). A leak whose links are not marked complete is checked:
    rows that are missing (counted in order, they are written in order) are added, then the leak is marked complete. Returns the
    number of links added. Visible links come from raw other_links_raw, hidden ones from hidden_links_raw."""
    added = 0
    rows = conn.execute(
        "SELECT l.id, r.other_links_raw, r.hidden_links_raw FROM leaks l JOIN raw_leaks r ON r.id = l.raw_leak_id "
        "WHERE NOT EXISTS (SELECT 1 FROM checkpoints c WHERE c.key = 'links_done:visible:' || l.id) "
        "AND r.other_links_raw IS NOT NULL AND r.other_links_raw != '[]' ORDER BY l.id LIMIT ?", (limit,)).fetchall()
    for leak_id, visible_raw, _hidden in rows:
        try:
            links = agent_db.unique_urls([u for u in json.loads(visible_raw) if isinstance(u, str) and u.strip()])
        except ValueError:
            links = []
        have_urls = {r[0] for r in conn.execute("SELECT url FROM leak_links WHERE leak_id = ? AND found_in = 'visible'", (str(leak_id),))}
        errors = 0
        if any(u not in have_urls for u in links):             # by URL, not by position: rows stored before the de-duplication may contain a repeat
            for url in [u for u in links if u not in have_urls]:
                try:
                    agent_db.enqueue_link(conn, leak_id, "visible", url)
                    added += 1
                except Exception:  # noqa: BLE001
                    errors += 1
        if not errors:
            checkpoints.set(conn, _links_marker(leak_id, "visible"), "1")
    hidden_rows = conn.execute(
        "SELECT l.id, r.hidden_links_raw FROM leaks l JOIN raw_leaks r ON r.id = l.raw_leak_id "
        "WHERE l.hidden_content_status = 'revealed' AND r.hidden_links_raw IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM checkpoints c WHERE c.key = 'links_done:hidden:' || l.id) ORDER BY l.id LIMIT ?", (limit,)).fetchall()
    for leak_id, hidden_raw in hidden_rows:
        try:
            links = agent_db.unique_urls([u for u in json.loads(hidden_raw).get("links", []) if isinstance(u, str) and u.strip()])
        except (ValueError, AttributeError):
            links = []
        have_urls = {r[0] for r in conn.execute("SELECT url FROM leak_links WHERE leak_id = ? AND found_in = 'hidden'", (str(leak_id),))}
        errors = 0
        for url in [u for u in links if u not in have_urls]:
            try:
                agent_db.enqueue_link(conn, leak_id, "hidden", url)
                added += 1
            except Exception:  # noqa: BLE001
                errors += 1
        if not errors:
            checkpoints.set(conn, _links_marker(leak_id, "hidden"), "1")
    return added


def store_thread(conn, site_id, thread, scrape_run_id=None, origin="live"):
    """Store one scraped thread. Links are enqueued as quarantined text rows; images stay URLs."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    digest = content_hash(thread.title, thread.body_text)
    with conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO raw_leaks (source_post_id, url, title_raw, body_text_raw, author_raw, posted_at, "
            "scraped_at, download_link_raw, other_links_raw, images_raw, views_count, replies_count, content_hash, "
            "scrape_run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (thread.source_post_id, thread.url, thread.title, thread.body_text, thread.author, thread.posted_at, now,
             thread.download_link, json.dumps(thread.links), json.dumps(thread.images), thread.views, thread.replies,
             digest, scrape_run_id))
        if cur.rowcount == 0:
            conn.execute("UPDATE leaks SET last_seen_at = ? WHERE site_id = ? AND external_id = ?",
                         (now, site_id, thread.source_post_id))
            existing = conn.execute("SELECT id FROM leaks WHERE site_id = ? AND external_id = ?",
                                    (site_id, thread.source_post_id)).fetchone()
            leak_id = existing[0] if existing else None
        if cur.rowcount == 0:
            errors = 0
            if leak_id and thread.links and not conn.execute(
                    "SELECT 1 FROM leak_links WHERE leak_id = ? LIMIT 1", (str(leak_id),)).fetchone():
                errors = _enqueue_links(conn, leak_id, thread.links)  # a crash after the leak row left it without links
                conn.commit()
            return StoreResult("duplicate", thread.source_post_id, leak_id=leak_id, link_errors=errors)
        raw_id = cur.lastrowid
        twin = conn.execute("SELECT id FROM raw_leaks WHERE content_hash = ? AND id != ? ORDER BY id LIMIT 1",
                            (digest, raw_id)).fetchone()
        leak_id = conn.execute(
            "INSERT INTO leaks (site_id, external_id, raw_leak_id, title, description, actor, published_at, download_link, "
            "raw_url, content_hash, images_json, hidden_content_status, origin, first_seen_at, last_seen_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (site_id, thread.source_post_id, raw_id, thread.title, thread.body_text, thread.author, thread.posted_at,
             thread.download_link, thread.url, digest, json.dumps(thread.images), thread.hidden_content_status,
             origin, now, now)).lastrowid
    errors = _enqueue_links(conn, leak_id, thread.links)
    if not errors:
        checkpoints.set(conn, _links_marker(leak_id, "visible"), "1")  # complete: reconcile_links skips this leak
    conn.commit()
    return StoreResult("new", thread.source_post_id, raw_id, leak_id, twin[0] if twin else None, errors)
