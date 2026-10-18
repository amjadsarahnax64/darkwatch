"""Older databases: created by the REAL db.py of earlier phases (read from the git tags), then opened by the dashboard and
by every tool. Never a 500; the safe migration adds what is missing, keeps all data, and writes a backup first."""
import importlib.util
import shutil
import sqlite3
import subprocess
import sys

import pytest
import requests

from core import config, db
from dashboard import server, app as dash_app
from tools import make_demo_db, migrate_db, run_analysis, run_backfill, run_dashboard, run_replies

OLD_TAGS = ["phase-2-done", "phase-9-done"]  # before alert states / before everything the later phases added
PAGES = ["/", "/alerts", "/urgent", "/leaks", "/attention", "/geo-review", "/replies", "/leaks/1"]


def old_db_module(tag, tmp_path):
    out = subprocess.run(["git", "show", f"{tag}:core/db.py"], cwd=config.ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip(f"git tag {tag} not available")
    path = tmp_path / f"old_db_{tag.replace('-', '_')}.py"
    path.write_text(out.stdout)
    spec = importlib.util.spec_from_file_location("old_db_" + tag.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(params=OLD_TAGS)
def old_db(request, tmp_path):
    module = old_db_module(request.param, tmp_path)
    path = tmp_path / "old.db"
    module.init_db(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO sites (id, name) VALUES (1, 'darkforums')")
    conn.execute("INSERT INTO leaks (id, site_id, external_id, title, description) VALUES (1, 1, 't-1', 'old leak', 'old body')")
    conn.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (1, 'palestine_leak', 'critical', 'old alert', '2026-01-01')")
    conn.commit()
    conn.close()
    assert db.schema_gaps(path), "the old schema must actually differ from the current one"
    return path


def test_gaps_are_listed_and_are_additions_only(old_db):
    gaps = db.schema_gaps(old_db)
    assert any("alerts.state" in g for g in gaps) and all(g.startswith("missing") for g in gaps)


def test_dashboard_shows_the_migration_page_not_a_500(old_db, tmp_path):
    before = old_db.read_bytes()
    with server.RunningDashboard(old_db, tmp_path, port=0) as dash:
        for page in PAGES:
            resp = requests.get(dash.url + page)
            assert resp.status_code == 503 and "needs a migration" in resp.text and "tools/migrate_db.py" in resp.text, page
        assert requests.get(dash.url + "/healthz").status_code == 200 and requests.get(dash.url + "/static/style.css").status_code == 200
    assert old_db.read_bytes() == before  # showing the page changed nothing


def test_run_dashboard_migrates_with_a_backup_and_every_page_works(old_db, tmp_path, monkeypatch):
    originals = sqlite3.connect(old_db).execute("SELECT title, description FROM leaks").fetchall()
    fixed = db.migrate_if_needed(old_db, backup_dir=tmp_path / "bk")
    assert fixed and not db.schema_gaps(old_db)
    backups = list((tmp_path / "bk").glob("*.db"))
    assert len(backups) == 1 and oct(backups[0].stat().st_mode & 0o777) == "0o600"
    assert sqlite3.connect(backups[0]).execute("SELECT COUNT(*) FROM leaks").fetchone()[0] == 1
    assert sqlite3.connect(old_db).execute("SELECT title, description FROM leaks").fetchall() == originals  # data intact
    row = sqlite3.connect(old_db).execute("SELECT state, acknowledged, message FROM alerts").fetchone()
    assert row == ("new", 0, "old alert")
    assert db.migrate_if_needed(old_db, backup_dir=tmp_path / "bk") == [] and len(list((tmp_path / "bk").glob("*.db"))) == 1  # idempotent
    with server.RunningDashboard(old_db, tmp_path, port=0) as dash:
        for page in PAGES:
            assert requests.get(dash.url + page).status_code == 200, page


def test_the_run_dashboard_tool_migrates_by_itself_and_no_migrate_keeps_the_page(old_db, tmp_path, monkeypatch, capsys):
    started = []
    monkeypatch.setattr(server, "build_server", lambda path, data_dir, port=None: started.append(path) or (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_dashboard.main(["--db", str(old_db), "--no-migrate"])
    assert db.schema_gaps(old_db)  # --no-migrate left the database alone
    with pytest.raises(KeyboardInterrupt):
        run_dashboard.main(["--db", str(old_db)])
    assert not db.schema_gaps(old_db) and "migrated" in capsys.readouterr().out
    assert list((old_db.parent / "backups").glob("old-premigration-*.db"))


def test_migrate_tool_check_and_run(old_db, tmp_path, capsys):
    assert migrate_db.main(["--db", str(old_db), "--check"]) == 1 and db.schema_gaps(old_db)
    assert migrate_db.main(["--db", str(old_db), "--backup-dir", str(tmp_path / "b2")]) == 0 and not db.schema_gaps(old_db)
    assert migrate_db.main(["--db", str(old_db)]) == 0 and "up to date" in capsys.readouterr().out
    assert migrate_db.main(["--db", str(tmp_path / "nope.db")]) == 2


def test_analysis_tool_opens_an_old_database_safely(old_db, tmp_path):
    # the old database has one un-analysed leak: use an unreachable LLM (fake call) so no network is used
    assert db.schema_gaps(old_db)
    from core import leak_analyzer
    db.migrate_if_needed(old_db, backup_dir=tmp_path / "bk")  # what run_analysis does first
    conn = db.connect(old_db)
    result = leak_analyzer.run_preliminary(conn, [], call=lambda *a, **k: (_ for _ in ()).throw(ConnectionError("no network in tests")))
    assert result.analyzed == 0 and len(result.failed) + len(result.unavailable) <= 1
    assert "migrate_if_needed" in open(run_analysis.__file__).read()


def test_reply_and_backfill_tools_migrate_an_old_database_on_the_mock(old_db, site, mock, tmp_path):
    monkey_env = {"SESSION_STORAGE_PATH": str(tmp_path / "s.json")}
    import os
    os.environ.update(monkey_env)
    try:
        assert run_replies.main(["--start", "--db", str(old_db), "--session-path", monkey_env["SESSION_STORAGE_PATH"], "--data-dir", str(site)]) == 0
        assert not db.schema_gaps(old_db), "run_replies must migrate first"
        shutil.copy(old_db, tmp_path / "again.db")
    finally:
        os.environ.pop("SESSION_STORAGE_PATH")
    # backfill on a fresh copy of an old database
    older = old_db_module("phase-2-done", tmp_path)
    path = tmp_path / "bf_old.db"
    older.init_db(path)
    assert db.schema_gaps(path)
    os.environ["ACCEPT_DELAY_SCALE"] = "0"
    try:
        assert run_backfill.main(["--start", "--db", str(path), "--max-pages", "1", "--data-dir", str(site),
                                  "--session-path", str(tmp_path / "s2.json")]) == 0
    finally:
        os.environ.pop("ACCEPT_DELAY_SCALE")
    assert not db.schema_gaps(path)


def test_demo_database_builds_and_every_page_renders(tmp_path):
    out = tmp_path / "demo" / "demo.db"
    make_demo_db.build(out)
    assert not db.schema_gaps(out)
    with pytest.raises(SystemExit):
        make_demo_db.build(out)  # refuses to touch an existing file
    with server.RunningDashboard(out, out.parent, port=0) as dash:
        for page in PAGES + ["/leaks/9", "/urgent"]:
            assert requests.get(dash.url + page).status_code == 200, page
        urgent = requests.get(dash.url + "/urgent").text
        assert "israel-only-section" in urgent and "Escaping demo" not in urgent
        assert "<script>alert('demo')" not in requests.get(dash.url + "/leaks/9").text


def test_demo_reply_status_comes_from_the_pipeline_function_and_live_equals_backfill(tmp_path):
    from core import reply_filter, watchlist
    out = tmp_path / "d" / "demo.db"
    make_demo_db.build(out)
    conn = db.connect(out)
    rows = {r["external_id"]: r for r in conn.execute("SELECT * FROM leaks")}
    for index, item in enumerate(make_demo_db.LEAKS, 1):
        if item.get("override"):
            continue
        match = watchlist.MatchResult(confirmed=item.get("confirmed", []), hints=item.get("weak_hint_only", []), weak_hint_only=item.get("weak_hint_only", []))
        decision = reply_filter.decide(match, item["geo"], item["interest"])
        row = rows[f"demo-{index}"]
        assert (row["hidden_content_status"], row["reply_layer"]) == (decision.status, decision.layer), item["title"]
    # the two israel_only demo leaks (one live, one backfill) get the SAME outcome (D-032)
    live, old = rows["demo-4"], rows["demo-5"]
    assert (live["origin"], old["origin"]) == ("live", "backfill")
    assert (live["hidden_content_status"], live["reply_layer"]) == (old["hidden_content_status"], old["reply_layer"]) == ("queued", "c_israel_only")


def test_run_dashboard_accepts_a_folder_with_one_db_and_defaults_the_data_dir_to_it(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "demo"
    make_demo_db.build(folder / "demo.db")
    assert run_dashboard.resolve_db(str(folder)) == folder / "demo.db" and run_dashboard.resolve_db(str(folder / "demo.db")) == folder / "demo.db"
    (folder / "second.db").write_bytes(b"")
    with pytest.raises(SystemExit):
        run_dashboard.resolve_db(str(folder))  # two .db files: the tool will not guess
    (folder / "second.db").unlink()
    seen = {}
    monkeypatch.setattr(server, "build_server", lambda path, data_dir, port=None: seen.update(path=path, data_dir=data_dir) or (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_dashboard.main(["--db", str(folder)])
    assert seen == {"path": str(folder / "demo.db"), "data_dir": str(folder)}  # the demo never reads the real data/BLOCKED.flag


def test_backups_and_demo_are_gitignored():
    for path in ("data/backups/x-premigration-1.db", "data/demo/demo.db"):
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=config.ROOT).returncode == 0, path
