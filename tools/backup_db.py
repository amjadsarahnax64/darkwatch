"""Consistent backups of the DarkWatch databases (P12-D). Manual start only (no cron, no service); local files only (mode 600).

  .venv/bin/python tools/backup_db.py --db data/darkwatch.db                 # one backup of darkwatch.db + request_budget.db
  .venv/bin/python tools/backup_db.py --db data/darkwatch.db --every 6       # foreground loop every 6 h (Ctrl-C or a KILL flag stops it)
  .venv/bin/python tools/backup_db.py --restore data/backups/darkwatch-<stamp>.db --to /new/folder   # restore into a NEW folder, verified

Uses the sqlite3 backup API (safe while the monitor writes), checks `integrity_check` on every copy, keeps the newest --keep (14) per
database. The session file / .env are NOT backed up (secrets). Backups hold real leak text: they stay in the gitignored data/backups/."""
import argparse
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import request_budget, scheduler  # noqa: E402

NAMES = {"darkwatch": "darkwatch.db", "request_budget": "request_budget.db"}


def _copy(src, dst):
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=60)
    os.close(os.open(dst, os.O_CREAT | os.O_RDWR, 0o600))      # created 0600, never briefly world-readable (D-078)
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    os.chmod(dst, 0o600)
    check = sqlite3.connect(str(dst))
    try:
        ok = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if ok != "ok":
        Path(dst).unlink(missing_ok=True)
        raise RuntimeError(f"integrity_check of the copy failed ({ok[:60]}): copy removed")


def backup_once(db_path, out_dir=None, keep=14, now=None):
    """Back up the database and the request-budget file next to it. Returns the list of written files."""
    db_path = Path(db_path)
    if not db_path.is_file():
        raise FileNotFoundError(f"no database at {db_path}")
    out_dir = Path(out_dir) if out_dir else db_path.parent / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    written = []
    for prefix, filename in NAMES.items():
        src = db_path if prefix == "darkwatch" else db_path.parent / filename
        if not src.is_file():
            continue
        dst = out_dir / f"{prefix}-{stamp}.db"
        _copy(src, dst)
        written.append(dst)
        old = sorted(out_dir.glob(f"{prefix}-2*.db"))
        for stale in old[:-keep] if keep > 0 else []:
            stale.unlink()
    if not written:
        raise FileNotFoundError(f"no database found at {db_path}")
    return written


def restore(backup, target_dir):
    """Restore a backup into a NEW (or empty) folder as darkwatch.db / request_budget.db. Never overwrites existing files."""
    backup, target_dir = Path(backup), Path(target_dir)
    prefix = backup.name.split("-", 1)[0]
    if prefix not in NAMES:
        raise ValueError("not a backup file made by this tool (darkwatch-*.db / request_budget-*.db)")
    target_dir.mkdir(parents=True, exist_ok=True)
    dst = target_dir / NAMES[prefix]
    if dst.exists():
        raise FileExistsError(f"{dst} exists: restore goes to an empty folder")
    os.close(os.open(dst, os.O_CREAT | os.O_RDWR, 0o600))
    shutil.copyfile(backup, dst)
    os.chmod(dst, 0o600)
    check = sqlite3.connect(str(dst))
    try:
        ok = check.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.DatabaseError:
        ok = "not a database"
    finally:
        check.close()
    if ok != "ok":
        dst.unlink()
        raise RuntimeError("the backup fails integrity_check: nothing restored")
    return dst


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="the darkwatch.db to back up")
    ap.add_argument("--out-dir")
    ap.add_argument("--keep", type=int, default=14)
    ap.add_argument("--every", type=float, help="hours; run in the foreground until Ctrl-C or a KILL/BLOCKED flag")
    ap.add_argument("--restore", help="backup file to restore")
    ap.add_argument("--to", help="NEW folder for --restore")
    args = ap.parse_args(argv)
    if args.restore:
        if not args.to:
            print("--restore needs --to <new folder>")
            return 2
        try:
            print("restored:", restore(args.restore, args.to))
        except (OSError, ValueError, RuntimeError) as exc:
            print("REFUSED:", exc)
            return 2
        return 0
    if not args.db:
        ap.print_help()
        return 0
    data_dir = Path(args.db).parent
    while True:
        try:
            for path in backup_once(args.db, args.out_dir, args.keep):
                print("backup:", path)
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            print("BACKUP FAILED:", type(exc).__name__, str(exc)[:120])
            return 1
        if not args.every:
            return 0
        deadline = time.time() + args.every * 3600
        try:
            while time.time() < deadline:
                if scheduler.scan_flags(data_dir):
                    print("stopped: a stop flag exists")
                    return 0
                time.sleep(5)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    sys.exit(main())
