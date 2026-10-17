"""Seed watchlist_terms from config/watchlist.yaml (idempotent; row count == yaml item count)."""
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import db  # noqa: E402
from core.normalize import normalize_text  # noqa: E402

YAML_PATH = ROOT / "config" / "watchlist.yaml"


def load_items(yaml_path=YAML_PATH):
    with open(yaml_path, encoding="utf-8") as fh:
        items = yaml.safe_load(fh)["items"]
    seen = set()
    for item in items:
        key = (item["type"], item["name"])
        if key in seen:
            raise ValueError(f"duplicate watchlist item {key}")
        seen.add(key)
    return items


def seed(db_path=None, yaml_path=YAML_PATH):
    """Make watchlist_terms mirror the yaml exactly. Returns the row count."""
    items = load_items(yaml_path)
    db.init_db(db_path)
    conn = db.connect(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM watchlist_terms")
            conn.executemany(
                "INSERT INTO watchlist_terms (term, term_type, canonical, aliases_json, language, hint_only) VALUES (?,?,?,?,?,?)",
                [(normalize_text(i["name"]), i["type"], i["name"],
                  json.dumps(i.get("aliases") or [], ensure_ascii=False), i.get("language", "ar"), int(bool(i.get("hint_only"))))
                 for i in items])
        return conn.execute("SELECT COUNT(*) FROM watchlist_terms").fetchone()[0]
    finally:
        conn.close()


if __name__ == "__main__":
    count = seed(sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"watchlist_terms rows: {count} / yaml items: {len(load_items())}")
