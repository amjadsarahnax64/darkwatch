"""Enqueue helpers for the agents' tables. The agents' db_writer is loaded BY PATH under a unique module
name (never imported normally, never run in this process beyond these insert_discovered_* helpers)."""
from core import db

_modules = {}


def _writer(unique, sub):
    if unique not in _modules:
        _modules[unique] = db._load_by_path(unique, db._agents_dir() / sub / "core" / "db_writer.py")
    return _modules[unique]


def enqueue_link(conn, leak_id, found_in, url):
    """Record a link as quarantined text (LinkAgent's insert_discovered_link). Never opens the link."""
    return _writer("dw_enqueue_link_writer", "link_agent").insert_discovered_link(conn, str(leak_id), found_in, url)


def enqueue_image(conn, leak_id, found_in, absolute_path):
    """Record an image (LOCAL absolute path, already downloaded) for the ImageAgent worker (insert_discovered_image). A NEW row, idempotent."""
    return _writer("dw_enqueue_image_writer", "image_agent").insert_discovered_image(conn, str(leak_id), found_in, absolute_path)
