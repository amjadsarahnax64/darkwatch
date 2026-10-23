import sqlite3

import pytest

from core import db
from core.normalize import normalize_text
from scripts import seed_watchlist


@pytest.fixture
def dbfile(tmp_path):
    path = tmp_path / "main.db"
    db.init_db(path)
    return path


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_init_db_idempotent_and_16_tables(dbfile):
    db.init_db(dbfile)
    conn = db.connect(dbfile)
    own = tables(conn) - {"sqlite_sequence"}
    assert len(own) == 18 and "link_review" in own and {"leak_images", "leak_links", "raw_leaks", "model_health"} <= own
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_urgent_is_view_with_latest_analysis(dbfile):
    conn = db.connect(dbfile)
    conn.execute("INSERT INTO sites(id,name) VALUES (1,'s')")
    conn.execute("INSERT INTO leaks(id,site_id,external_id) VALUES (1,1,'t-1'),(2,1,'t-2')")
    conn.executemany(
        "INSERT INTO leak_analysis(leak_id,pass_type,geo_classification,analyzed_at) VALUES (?,?,?,?)",
        [(1, "preliminary", "palestine", "2026-01-01"), (1, "full", "ambiguous", "2026-01-02"),
         (2, "preliminary", "israel_only", "2026-01-01")])
    conn.commit()
    assert conn.execute("SELECT type FROM sqlite_master WHERE name='urgent_leaks'").fetchone()[0] == "view"
    assert [r["id"] for r in conn.execute("SELECT id FROM urgent_leaks")] == [2]


def test_raw_leaks_immutable_except_reply_columns(dbfile):
    conn = db.connect(dbfile)
    conn.execute("INSERT INTO raw_leaks(source_post_id,title_raw) VALUES ('t-1','x')")
    conn.commit()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE raw_leaks SET title_raw='y' WHERE source_post_id='t-1'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM raw_leaks")
    for verb in ("INSERT OR IGNORE", "INSERT"):
        cur = conn.execute(verb + " INTO raw_leaks(source_post_id,title_raw) VALUES ('t-1','dup')")
        assert cur.rowcount == 0
    cur = conn.execute("INSERT OR REPLACE INTO raw_leaks(source_post_id,title_raw) VALUES ('t-1','HACK')")
    assert cur.rowcount == 0
    assert conn.execute("SELECT title_raw FROM raw_leaks").fetchone()[0] == "x"
    conn.execute("UPDATE raw_leaks SET reply_status='succeeded', hidden_body_text_raw='h' WHERE source_post_id='t-1'")


def test_one_successful_reply_per_thread(dbfile):
    conn = db.connect(dbfile)
    conn.execute("INSERT INTO sites(id,name) VALUES (1,'s')")
    row = "INSERT INTO site_interactions(site_id,thread_id,action_type,status) VALUES (1,'t-1','reply',?)"
    conn.execute(row, ("failed",))
    conn.execute(row, ("success",))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(row, ("success",))


def test_agent_helpers_work_on_main_db(dbfile):
    import importlib.util
    path = db._agents_dir() / "image_agent" / "core" / "db_writer.py"
    spec = importlib.util.spec_from_file_location("dw_test_image_writer", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    conn = db.connect(dbfile)
    a = mod.insert_discovered_image(conn, "1", "visible", "/nonexistent/a.png")
    b = mod.insert_discovered_image(conn, "1", "visible", "/nonexistent/a.png")
    assert a == b


def test_normalize():
    assert normalize_text("  إِسْرائيل  ÉCOLE ") == "اسرائيل école"
    assert normalize_text("مدرسة") == normalize_text("مدرســه")


def test_seed_count_matches_yaml(tmp_path):
    path = tmp_path / "w.db"
    count = seed_watchlist.seed(path)
    assert count == len(seed_watchlist.load_items()) > 100
    assert seed_watchlist.seed(path) == count


def test_hint_only_flags_and_full_names_present(tmp_path):
    path = tmp_path / "w.db"
    seed_watchlist.seed(path)
    conn = db.connect(path)
    hint = {r["canonical"] for r in conn.execute("SELECT canonical FROM watchlist_terms WHERE hint_only=1")}
    assert {"وزارة الصحة", "البنك العربي", "حضارة", "جامعة الاستقلال", "البنك الوطني"} <= hint
    assert "بنك فلسطين" not in hint
    aliases = " ".join(r[0] for r in conn.execute("SELECT aliases_json FROM watchlist_terms"))
    for full in ("Palestine Exchange", "Palestine Monetary Authority", "Ooredoo Palestine"):
        assert full in aliases or conn.execute("SELECT 1 FROM watchlist_terms WHERE aliases_json LIKE ?", ("%" + full + "%",)).fetchone()


def test_init_db_migrates_old_watchlist_table(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE watchlist_terms (id INTEGER PRIMARY KEY, term TEXT NOT NULL, term_type TEXT, canonical TEXT, aliases_json TEXT, language TEXT)")
    c.commit(); c.close()
    db.init_db(path)
    cols = {r[1] for r in db.connect(path).execute("PRAGMA table_info(watchlist_terms)")}
    assert "hint_only" in cols
