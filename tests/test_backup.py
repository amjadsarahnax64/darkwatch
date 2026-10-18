"""P12-D: backup tool - consistent copies while writing, pruning, mode 600, restore into a new folder, refusals."""
import os
import sqlite3
import stat
import subprocess
import sys
import threading

import pytest

from core import config, db, request_budget
from tools import backup_db


@pytest.fixture
def data(tmp_path):
    path = tmp_path / "darkwatch.db"
    db.init_db(path)
    c = db.connect(path)
    c.execute("INSERT INTO sites (name, base_url) VALUES ('x','y')")
    c.commit()
    c.close()
    request_budget.charge(tmp_path, "read", 100, 1000)
    return tmp_path


def test_backup_copies_both_databases_with_mode_600_and_they_pass_integrity(data):
    files = backup_db.backup_once(data / "darkwatch.db")
    assert {f.name.split("-")[0] for f in files} == {"darkwatch", "request_budget"}
    for f in files:
        assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
        assert sqlite3.connect(f).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert stat.S_IMODE(os.stat(data / "backups").st_mode) == 0o700


def test_old_backups_are_pruned_to_keep(data):
    from datetime import datetime, timedelta
    t = datetime(2026, 1, 1)
    for i in range(5):
        backup_db.backup_once(data / "darkwatch.db", keep=2, now=t + timedelta(minutes=i))
    assert len(list((data / "backups").glob("darkwatch-*.db"))) == 2 and len(list((data / "backups").glob("request_budget-*.db"))) == 2


def test_backup_while_another_process_writes_is_consistent(data):
    stop = threading.Event()

    def writer():
        c = db.connect(data / "darkwatch.db")
        i = 0
        while not stop.is_set():
            c.execute("INSERT INTO checkpoints (key, value) VALUES (?, 'v') ON CONFLICT(key) DO UPDATE SET value = 'w'", (f"k{i % 50}",))
            c.commit()
            i += 1
    t = threading.Thread(target=writer)
    t.start()
    try:
        for _ in range(5):
            for f in backup_db.backup_once(data / "darkwatch.db", keep=3):
                assert sqlite3.connect(f).execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        stop.set()
        t.join()


def test_restore_into_a_new_folder_gives_the_same_data_and_never_overwrites(data, tmp_path):
    files = backup_db.backup_once(data / "darkwatch.db")
    main = next(f for f in files if f.name.startswith("darkwatch-"))
    budget = next(f for f in files if f.name.startswith("request_budget-"))
    new = tmp_path / "restored"
    dst = backup_db.restore(main, new)
    backup_db.restore(budget, new)
    assert sqlite3.connect(dst).execute("SELECT COUNT(*) FROM sites").fetchone()[0] == 1
    assert request_budget.usage(new)[0] == 1  # the budget history came back too
    assert db.schema_gaps(dst) == []
    with pytest.raises(FileExistsError):
        backup_db.restore(main, new)
    with pytest.raises(ValueError):
        backup_db.restore(tmp_path / "other.db", tmp_path / "n2")


def test_a_corrupt_backup_is_refused_on_restore(tmp_path):
    bad = tmp_path / "darkwatch-20260101-000000.db"
    bad.write_bytes(b"not a database" * 100)
    with pytest.raises((RuntimeError, sqlite3.DatabaseError)):
        backup_db.restore(bad, tmp_path / "r")
    assert not (tmp_path / "r" / "darkwatch.db").exists()


def test_cli_one_backup_and_restore(data, tmp_path):
    r = subprocess.run([sys.executable, "tools/backup_db.py", "--db", str(data / "darkwatch.db")], cwd=config.ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and "backup:" in r.stdout
    f = next((data / "backups").glob("darkwatch-*.db"))
    r2 = subprocess.run([sys.executable, "tools/backup_db.py", "--restore", str(f), "--to", str(tmp_path / "rr")], cwd=config.ROOT, capture_output=True, text=True)
    assert r2.returncode == 0 and (tmp_path / "rr" / "darkwatch.db").is_file()
    r3 = subprocess.run([sys.executable, "tools/backup_db.py", "--db", str(data / "missing.db")], cwd=config.ROOT, capture_output=True, text=True)
    assert r3.returncode == 1
