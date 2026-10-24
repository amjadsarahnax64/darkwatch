"""Pre-flight before the first real monitoring window (P12-A). READ-ONLY and OFFLINE: no network, no site, no proxy, no Discord.

Prints one line per check (OK / WARN / FAIL). Exit code 1 if any FAIL. Never prints values of .env, only whether a NAME is set.
Run:  .venv/bin/python tools/preflight_window.py [--db data/darkwatch.db] [--data-dir data]
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import dotenv_values  # noqa: E402

from core import config, db, request_budget, scheduler, site_guard  # noqa: E402

REQUIRED_ENV = ["SITE_USERNAME", "SITE_PASSWORD", "SITE_REAL_BASE_URL"]
OPTIONAL_ENV = ["DISCORD_WEBHOOK_URL"]
PHASE_TAGS = [f"phase-{n}-done" for n in range(1, 13)]


def git(*args):
    r = subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def run_checks(db_path, data_dir, session=False):
    """Returns a list of (level, text)."""
    out = []
    add = lambda level, text: out.append((level, text))
    values = dotenv_values(config.ROOT / ".env") if (config.ROOT / ".env").is_file() else {}
    for name in REQUIRED_ENV:
        ok = bool((values.get(name) or os.environ.get(name) or "").strip())
        add("OK" if ok else "FAIL", f".env name {name}: {'set' if ok else 'MISSING'}")
    for name in OPTIONAL_ENV:
        ok = bool((values.get(name) or os.environ.get(name) or "").strip())
        add("OK" if ok else "WARN", f".env name {name}: {'set' if ok else 'unset (no Discord alerts)'}")
    add("OK" if site_guard.is_loopback_host(__import__("urllib.parse").parse.urlparse(config.SITE_BASE_URL).hostname) else "FAIL",
        "SITE_BASE_URL is the local mock (the real URL lives only in SITE_REAL_BASE_URL)")
    flag = scheduler.scan_flags(data_dir)
    add("FAIL" if flag else "OK", f"stop flag: {flag}" if flag else "no BLOCKED.flag / KILL_*.flag")
    add("FAIL" if scheduler.lock_held(data_dir) else "OK", "a monitor is already running" if scheduler.lock_held(data_dir) else "no monitor running")
    try:
        total, historical, last = site_guard.ledger_total(data_dir)
        add("OK", f"real-site request ledger readable: {total} contacts ever ({historical} historical, phase 6 on 2026-10-17); last: {last}")
    except site_guard.LedgerError as exc:
        add("FAIL", f"{exc}: run tools/backfill_real_site_ledger.py (the pilot refuses without the ledger)")
    n, _ = request_budget.count_real(data_dir)
    docs_used = request_budget.total_used(data_dir, "pilot")
    add("OK" if n == 0 else "WARN", f"pilot budget used: {docs_used} DOCUMENT reads (the unit of every cap: pilot {config.PILOT_MAX_REQUESTS}, {config.READ_MAX_PER_HOUR}/h, {config.READ_MAX_PER_DAY}/day). "
        f"Ledger lines are NOT reads: a browser loads css/js with each page, about 15 lines per document read (first pilot: 5 documents = 74 lines). Real-host requests recorded since the "
        f"per-request counter began: {n}; sub-resources are guarded apart (max {config.SUBRESOURCE_MAX_PER_DOCUMENT} per document, {config.SUBRESOURCE_MAX_PER_HOUR}/h). "
        "The 6 historical contacts of phase 6 are counted by the ledger line above, not here")
    done = (Path(data_dir) / site_guard.DONE_FLAG).exists()
    gate = site_guard.gate_open(data_dir)
    if session:      # D-083: PILOT_DONE.flag is expected after the pilot and is NOT touched; a session has its own gate flag
        add("OK", "PILOT_DONE.flag present (the pilot is finished; a supervised session does not need it removed)" if done else "no PILOT_DONE.flag")
        info = site_guard.session_info(data_dir)
        add("OK" if info else "WARN", f"session gate open for session {info['session_id']} (written by open_pilot_gate.py --session --open only)" if info else
            "session gate closed (the owner opens it with tools/open_pilot_gate.py --session --open)")
    else:
        add("FAIL" if done else "OK", "PILOT_DONE.flag exists: the gate is closed for good" if done else
            ("pilot gate flag present (written by open_pilot_gate.py only)" if gate else "pilot gate closed (open it only with tools/open_pilot_gate.py)"))
    if Path(db_path).is_file():
        gaps = db.schema_gaps(db_path)
        add("FAIL" if gaps else "OK", f"database schema gaps: {gaps}" if gaps else "database schema is current")
        broad = db.permission_report(db_path)
        add("WARN" if broad else "OK", f"database files broader than 0600 (they hold real leak text): {broad}; opening them with the project code tightens them" if broad else "database files are 0600")
    else:
        add("WARN", f"database {db_path} does not exist yet (created at the first start)")
    used = request_budget.total_used(data_dir, "pilot")
    add("OK", f"pilot caps: {config.PILOT_MAX_LEAKS} leaks, {config.PILOT_MAX_REQUESTS} reads in total ({used} used), newest page only")
    add("OK", f"read budget: {config.READ_MAX_PER_HOUR}/h, {config.READ_MAX_PER_DAY}/day; interval {config.LIVE_INTERVAL_SECONDS}s +-{int(config.LIVE_JITTER * 100)}%")
    sess = Path(values.get("SESSION_STORAGE_PATH") or "./data/darkforums_session.json")
    sess = sess if sess.is_absolute() else config.ROOT / sess
    add("OK" if sess.is_file() else "WARN", "saved session exists" if sess.is_file() else "no saved session: the first start logs in automatically (cap 3 attempts)")
    free_gb = shutil.disk_usage(data_dir if Path(data_dir).is_dir() else config.ROOT).free / 1e9
    add("OK" if free_gb >= 1 else "FAIL", f"free disk: {free_gb:.1f} GB")
    tags = (git("tag") or "").split()
    missing = [t for t in PHASE_TAGS if t not in tags]
    add("OK" if not missing else "WARN", "phase tags 1-12 present" if not missing else f"missing tags: {', '.join(missing)}")
    dirty = git("status", "--porcelain", "--untracked-files=no")
    add("OK" if dirty == "" else "WARN", "git tree clean" if dirty == "" else "git tree has uncommitted changes")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(db.DB_PATH))
    ap.add_argument("--data-dir")
    ap.add_argument("--session", action="store_true", help="checks for a supervised session (PILOT_DONE.flag is expected)")
    args = ap.parse_args(argv)
    data_dir = args.data_dir or str(Path(args.db).parent)
    results = run_checks(args.db, data_dir, session=args.session)
    for level, text in results:
        print(f"[{level:4}] {text}")
    fails = sum(level == "FAIL" for level, _ in results)
    print("READY" if not fails else f"NOT READY: {fails} failing check(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
