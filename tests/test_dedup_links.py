"""D-063 (found by tools/agents_full_e2e.py): the LinkAgent's insert is not idempotent, so a URL repeated inside one post must be queued ONCE."""
import json
import sqlite3

from adapters.darkforums.thread_scraper import ThreadData
from core import agent_db, db, dedup


def mk(tmp_path):
    db.init_db(tmp_path / "d.db")
    c = db.connect(tmp_path / "d.db")
    c.row_factory = sqlite3.Row
    return c, dedup.ensure_site(c)


def test_unique_urls_keeps_order_and_drops_repeats_and_non_text():
    assert agent_db.unique_urls(["a", "b", "a", None, "c", "b"]) == ["a", "b", "c"]


def test_a_url_repeated_in_one_post_is_queued_once(tmp_path):
    c, site = mk(tmp_path)
    res = dedup.store_thread(c, site, ThreadData("t-1", "1", "http://127.0.0.1:8765/Thread-1", "t", body_text="b", links=["http://x.example.invalid/a", "http://x.example.invalid/a", "http://y.example.invalid/b"]))
    assert c.execute("SELECT COUNT(*) FROM leak_links WHERE leak_id = ?", (str(res.leak_id),)).fetchone()[0] == 2


def test_reconcile_does_not_add_the_duplicate_back(tmp_path):
    c, site = mk(tmp_path)
    res = dedup.store_thread(c, site, ThreadData("t-2", "2", "http://127.0.0.1:8765/Thread-2", "t", body_text="b", links=["http://x.example.invalid/a", "http://x.example.invalid/a"]))
    c.execute("DELETE FROM checkpoints WHERE key LIKE 'links_done:%'")
    c.commit()
    dedup.reconcile_links(c)
    assert c.execute("SELECT COUNT(*) FROM leak_links WHERE leak_id = ?", (str(res.leak_id),)).fetchone()[0] == 1
