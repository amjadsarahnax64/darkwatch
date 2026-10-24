"""D-077 / D-078: the site's hidden-content placeholder (text-based), the Monitor page breakdown, and 0600 database files. Synthetic text only; no model, no network."""
import logging
import os
import stat

import pytest

from core import db, dedup, hidden_placeholder as hp, leak_analyzer, llm_client, request_budget, site_guard

TITLE = "Argentina School Database"
REAL = "Argentina School Data Leak\nHidden Content\nYou must reply to this thread to view this content or\nupgrade your account.\nNote: Upgrade your account to see all hidden content on every post without replying."
VARIANTS = [
    REAL,
    "Hidden Content / You must reply to this thread to view this content or upgrade your account. / Note: Upgrade your account to see all hidden content on every post without replying.",
    REAL.upper(),
    REAL.lower(),
    REAL.replace(" ", "\n"),                                             # a line break between every word
    REAL.replace("\n", "\r\n"),
    "Hidden   Content\n\n\nYou  must reply   to this thread\nto view this content   or upgrade your account.",
    "Note: Upgrade your account to see all hidden content on every post without replying.",     # only the note
    "You must reply to this thread to view this content.",                                       # no heading, no upgrade part
]


@pytest.mark.parametrize("text", VARIANTS)
def test_every_variant_is_detected_and_stripped(text):
    assert hp.detect(text)
    left = hp.strip(text)
    assert "must reply" not in left.lower() and "upgrade your account" not in left.lower() and "hidden content" not in left.lower()


@pytest.mark.parametrize("text", ["A normal post about a database of 10k users", "hidden content of the post is shown below", "please reply to this thread", "upgrade your account today for 5 USD", "", None, 42])
def test_ordinary_text_is_not_the_placeholder(text):
    assert not hp.detect(text) and hp.strip(text) == text and not hp.only_placeholder("t", text)


def test_only_placeholder_means_nothing_else_of_substance():
    assert hp.only_placeholder(TITLE, REAL)
    assert hp.only_placeholder(TITLE, VARIANTS[1])
    real = "Customer table of a shop: " + "name, email, phone, address, order history, hashed passwords. " * 3
    assert not hp.only_placeholder(TITLE, real + "\n" + REAL)             # real content next to the notice: the model still gets it
    assert "must reply" not in hp.strip(real + "\n" + REAL).lower() and real.strip()[:30] in hp.strip(real + "\n" + REAL)
    assert hp.only_placeholder("Arabic title", "عنوان\n" + REAL)


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "a.db"
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def add_leak(conn, ext, title, body):
    return conn.execute("INSERT INTO leaks (site_id, external_id, title, description, origin, published_at) VALUES (?,?,?,?,?,?)",
                        (dedup.ensure_site(conn), ext, title, body, "live", "2026-01-01 00:00:00")).lastrowid


def never(*a, **k):
    raise AssertionError("the model must not be called")


NOTICE = "Hidden Content\nYou must reply to this thread to view this content or\nupgrade your account.\nNote: Upgrade your account to see all hidden content on every post without replying."


def test_a_post_with_nothing_visible_at_all_is_not_sent_to_the_model(conn):
    lid = add_leak(conn, "ph", "", NOTICE)                               # D-081: no title and no visible text = the only code-only case
    res = leak_analyzer.run_preliminary(conn, [], call=never)
    assert res.analyzed == 1 and not res.failed
    row = conn.execute("SELECT * FROM leak_analysis WHERE leak_id = ?", (lid,)).fetchone()
    assert row["category"] == "hidden content only" and row["model_used"] is None and row["needs_reanalysis"] == 0 and row["geo_classification"] == "not_applicable"
    assert hp.is_partial_summary(row["summary"])
    assert tuple(conn.execute("SELECT hidden_content_status, reply_layer FROM leaks WHERE id = ?", (lid,)).fetchone()) == ("queued", "d_partial")      # D-089: nothing visible = never archived blindly
    leak_analyzer.run_preliminary(conn, [], call=never)                  # idempotent
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis").fetchone()[0] == 1


def test_placeholder_next_to_real_text_goes_to_the_model_without_the_notice(conn):
    body = "Customer table of a shop: " + "name, email, phone, address, order history, hashed passwords. " * 3 + "\n" + REAL
    add_leak(conn, "ph3", TITLE, body)
    seen = {}

    def call(model, messages, max_tokens, **kw):
        seen["prompt"] = messages[1]["content"]
        raise llm_client.LLMUnavailableError("stop here")
    leak_analyzer.run_preliminary(conn, [], call=call)
    assert "Customer table" in seen["prompt"] and "must reply to this thread" not in seen["prompt"].lower() and "upgrade your account" not in seen["prompt"].lower()


def test_the_reevaluation_tool_is_dry_by_default_idempotent_and_leaves_analysed_leaks(conn, tmp_path, capsys, monkeypatch):
    from tools import reevaluate_hidden
    monkeypatch.setattr(llm_client, "call_llm", never)
    blank = add_leak(conn, "t1", "", NOTICE)
    titled = add_leak(conn, "t2", TITLE, REAL)
    done = add_leak(conn, "t3", "other", REAL)
    conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, geo_classification, model_used, analyzed_at) VALUES (?, 'preliminary', 'x', 'not_applicable', 'm', '2026-01-01')", (done,))
    conn.execute("INSERT INTO leaks (site_id, external_id, title, description, origin) VALUES (?, 'n', 'plain', 'plain text', 'live')", (dedup.ensure_site(conn),))
    conn.commit()
    path = str(tmp_path / "a.db")
    assert reevaluate_hidden.main(["--db", path]) == 0
    out = capsys.readouterr().out
    assert f"leak {blank} (t1): nothing_visible" in out and f"leak {titled} (t2): needs_model" in out and f"leak {done} (t3): already_analysed" in out and "DRY RUN: 1 leak(s)" in out
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis").fetchone()[0] == 1            # nothing written
    assert reevaluate_hidden.main(["--db", path, "--apply"]) == 0                           # no --use-model: only the nothing-visible leak is written, no model call
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis WHERE leak_id = ?", (blank,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis WHERE leak_id = ?", (titled,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis WHERE leak_id = ?", (done,)).fetchone()[0] == 1
    reevaluate_hidden.main(["--db", path, "--apply"])
    assert conn.execute("SELECT COUNT(*) FROM leak_analysis WHERE leak_id = ?", (blank,)).fetchone()[0] == 1       # idempotent


def test_the_dashboard_shows_the_hidden_content_badge_and_a_correct_monitor_breakdown(conn, tmp_path):
    from dashboard.app import create_app
    lid = add_leak(conn, "d1", TITLE, REAL)
    plain = add_leak(conn, "d2", "A plain post", "no notice here")
    conn.commit()
    data = tmp_path / "dd"
    data.mkdir()
    site_guard.ledger_append(data, {"event": "request", "id": "hist-1", "historical": True, "host": "forum.example.invalid", "ts": "2026-10-17T16:38:00Z"})
    for i in range(7):
        site_guard.ledger_append(data, {"event": "request", "id": f"r{i}", "historical": False, "host": "forum.example.invalid", "ts": "2026-10-23T21:04:45Z", "method": "GET"})
    for _ in range(2):
        request_budget.bump_total(data, "pilot")
    app = create_app(db_path=str(tmp_path / "a.db"), data_dir=str(data))
    client = app.test_client()
    assert "hidden content (needs reply to reveal)" in client.get(f"/leaks/{lid}").get_data(as_text=True)
    assert "hidden content (needs reply to reveal)" not in client.get(f"/leaks/{plain}").get_data(as_text=True)
    assert "hidden content (needs reply to reveal)" in client.get("/leaks").get_data(as_text=True)
    page = client.get("/monitor").get_data(as_text=True)
    assert "must be 0" not in page
    assert "1 (phase 6" in page and "2 / 25" in page and "7 = 2 document(s) + 5 sub-resource request(s)" in page


# ---- D-078: 0600
def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_new_databases_are_0600_even_with_a_permissive_umask(tmp_path):
    old = os.umask(0o000)
    try:
        path = tmp_path / "n.db"
        c = db.connect(path)
        c.execute("CREATE TABLE t (x)"); c.execute("INSERT INTO t VALUES (1)"); c.commit()
        c = db.connect(path)                                   # the -wal exists after the first write
        c.close()
    finally:
        os.umask(old)
    files = [p for p in (path, tmp_path / "n.db-wal", tmp_path / "n.db-shm") if p.exists()]
    assert path in files and all(mode(p) == 0o600 for p in files), [(p.name, oct(mode(p))) for p in files]


def test_broader_files_are_tightened_with_a_warning_and_reported(tmp_path, caplog):
    path = tmp_path / "b.db"
    db.connect(path).close()
    os.chmod(path, 0o644)
    assert db.permission_report(path) == [("b.db", "0o644")]
    db._WARNED_PERMS.discard(str(path))
    with caplog.at_level(logging.WARNING, logger="core.db"):
        db.connect(path).close()
    assert mode(path) == 0o600 and db.permission_report(path) == []
    assert any("broader than 0600" in r.message and "b.db 0o644" in r.message for r in caplog.records)


def test_backups_and_restores_are_0600_even_with_a_permissive_umask(tmp_path):
    from tools import backup_db
    path = tmp_path / "darkwatch.db"
    db.init_db(path)
    old = os.umask(0o000)
    try:
        written = backup_db.backup_once(path)
        restored = backup_db.restore(written[0], tmp_path / "restore")
    finally:
        os.umask(old)
    assert written and all(mode(p) == 0o600 for p in written) and mode(restored) == 0o600 and mode(tmp_path / "backups") == 0o700


def test_the_migration_backup_is_0600(tmp_path):
    path = tmp_path / "m.db"
    db.init_db(path)
    c = db.connect(path)
    c.execute("DROP TABLE link_review"); c.commit(); c.close()
    old = os.umask(0o000)
    try:
        db.migrate_if_needed(path)
    finally:
        os.umask(old)
    backups = list((tmp_path / "backups").glob("*.db"))
    assert backups and all(mode(b) == 0o600 for b in backups)
