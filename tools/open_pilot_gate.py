"""Open (or close) the PILOT gate (PILOT_GATE.md, owner decision 17: automatic, no signature). NEVER run by the build on its own.

  .venv/bin/python tools/open_pilot_gate.py            # DRY RUN: runs every check, prints the result, writes NOTHING
  .venv/bin/python tools/open_pilot_gate.py --open     # all checks green -> signed data/PILOT_GATE_OPEN.flag (expires after 6 h); replies stay OFF unless --with-reply (signed REPLY_ON.flag)
  .venv/bin/python tools/open_pilot_gate.py --close    # PILOT_DONE.flag, gate flag and reply switch removed (the pilot is over)

Checks: tags phase-1..12-done; `run_acceptance.py --upto 13` without FAIL; no BLOCKED.flag / KILL_*.flag; no PILOT_DONE.flag; site_lock held by
claude (acquired here if free); SITE_REAL_BASE_URL set; the reply preflight (tools/preflight_reply.py) is green. The flags carry an HMAC
(core/site_guard.py): creating the file by hand opens nothing."""
import argparse
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, scheduler, site_guard  # noqa: E402

WORKSPACE = config.ROOT.parent
PHASE_TAGS = [f"phase-{n}-done" for n in range(1, 13)]


def run(cmd, **kw):
    return subprocess.run(cmd, cwd=config.ROOT, capture_output=True, text=True, **kw)


def check_tags(runner=run):
    out = runner(["git", "tag"]).stdout.split()
    missing = [t for t in PHASE_TAGS if t not in out]
    return (not missing, "phase tags 1-12 present" if not missing else f"missing tags: {', '.join(missing)}")


def check_acceptance(runner=run):
    r = runner([sys.executable, str(WORKSPACE / "acceptance" / "run_acceptance.py"), "--build", str(config.ROOT), "--upto", "13"], timeout=3600)
    fails = [line for line in r.stdout.splitlines() if line.startswith("FAIL")]
    digest = hashlib.sha256(r.stdout.encode()).hexdigest()[:16]
    return (r.returncode == 0 and not fails, f"acceptance --upto 13: {'no FAIL' if not fails and r.returncode == 0 else 'FAIL items: ' + '; '.join(fails[:3])} (sha {digest})")


def check_flags(data_dir, session=False):
    flag = scheduler.scan_flags(data_dir)
    if flag:
        return False, f"stop flag present: {flag}"
    if session:       # D-083: after the pilot PILOT_DONE.flag is EXPECTED; it is never touched
        return True, "no BLOCKED/KILL flag (PILOT_DONE.flag is left as it is)"
    if (Path(data_dir) / site_guard.DONE_FLAG).exists():
        return False, "PILOT_DONE.flag exists: the pilot already ran; only the owner deletes it"
    return True, "no BLOCKED/KILL flag, no PILOT_DONE.flag"


def check_site_lock(runner=run, acquire=False):
    lock = str(WORKSPACE / "scripts" / "site_lock.sh")
    status = runner(["bash", lock, "status"]).stdout
    if "holder=claude" in status:
        return True, "site lock held by claude"
    if not acquire:  # a dry run writes nothing, so it does not take the lock
        return ("LOCKED" not in status and "BLOCKED FLAG" not in status), "site lock is free (it is acquired by --open)" if "LOCKED" not in status else "site lock is held by someone else"
    got = runner(["bash", lock, "acquire", "claude"])
    return (got.returncode == 0, "site lock acquired by claude" if got.returncode == 0 else f"site lock refused: {got.stdout.strip()[:80]}")


def check_real_url():
    ok = bool(site_guard.real_host())
    return ok, "SITE_REAL_BASE_URL is set" if ok else "SITE_REAL_BASE_URL is not set"


def check_reply_preflight(data_dir, db_path=None):
    try:
        from tools import preflight_reply
    except ImportError:
        return False, "tools/preflight_reply.py is missing"
    results = preflight_reply.run_checks(data_dir, db_path)
    bad = [text for level, text in results if level == "FAIL"]
    return (not bad, "reply preflight green" if not bad else "reply preflight: " + "; ".join(bad[:3]))


def check_env_clean():
    bad = [k for k in ("DARKWATCH_DISCORD_MODE", "DARKWATCH_LINK_WRAPPER", "DARKWATCH_DISCORD_DRYRUN_FILE", "DARKWATCH_REQUEUE_SPACING_S") if os.environ.get(k)]
    return (not bad), ("test/rehearsal switches are unset" if not bad else "unset these before opening the gate: " + ", ".join(bad))


def run_checks(data_dir, runner=run, db_path=None, acquire_lock=False, session=False):
    return [("env", *check_env_clean()), ("tags", *check_tags(runner)), ("flags", *check_flags(data_dir, session)), ("real_url", *check_real_url()),
            ("reply_preflight", *((True, "not needed: a supervised session never replies") if session else check_reply_preflight(data_dir, db_path))), ("acceptance", *check_acceptance(runner)),
            ("site_lock", *check_site_lock(runner, acquire_lock))]


def open_gate(data_dir, results, runner=run, with_reply=False):
    head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
    info = {"git_head": head, "checks": {name: text for name, ok, text in results}}
    gate = site_guard.write_signed_flag(data_dir, site_guard.GATE_FLAG, info)
    reply = site_guard.write_signed_flag(data_dir, site_guard.REPLY_ON_FLAG, {"opened_with": head}) if with_reply else None   # D-061: the first pilot never replies
    return gate, reply


def main(argv=None, runner=run):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir")
    ap.add_argument("--db", help="darkwatch.db (default: <data dir>/darkwatch.db): checked for reply claims without a result")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--open", action="store_true")
    group.add_argument("--close", action="store_true")
    ap.add_argument("--session", action="store_true", help="open (or with --close, close) a SUPERVISED SESSION gate (SESSION_GATE_OPEN.flag, 6 h, never replies) instead of the pilot gate; PILOT_DONE.flag is left alone")
    ap.add_argument("--allow-relogin", type=int, default=0, help=f"with --session: how many session renewals (re-logins) this session may make (default 0, max {config.RELOGIN_MAX_PER_SESSION}); stored in the signed gate flag")
    ap.add_argument("--with-reply", action="store_true", help="ALSO turn the reply switch on (stage 2 of the pilot, a separate owner decision; default: replies stay OFF)")
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
    if args.close and args.session:
        print("session closed:", site_guard.close_session(data_dir, "closed by the owner"))
        return 0
    if args.close:
        print("closed:", site_guard.close_gate(data_dir, "closed by the owner"))
        return 0
    if not 0 <= args.allow_relogin <= config.RELOGIN_MAX_PER_SESSION or (args.allow_relogin and not args.session):
        print(f"REFUSED: --allow-relogin is only for --session and must be 0..{config.RELOGIN_MAX_PER_SESSION}")
        return 2
    if args.session and args.with_reply:
        print("REFUSED: a supervised session never replies")
        return 2
    db_path = Path(args.db) if args.db else data_dir / "darkwatch.db"
    results = run_checks(data_dir, runner, db_path, acquire_lock=args.open, session=args.session)
    for name, ok, text in results:
        print(f"[{'OK' if ok else 'FAIL'}] {name}: {text}")
    if not all(ok for _, ok, _ in results):
        print("GATE STAYS CLOSED")
        return 1
    if not args.open:
        print("all checks green (dry run: nothing written; use --open)")
        return 0
    if args.session:
        head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
        session_id = "s" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        gate = site_guard.write_signed_flag(data_dir, site_guard.SESSION_GATE_FLAG, {"session_id": session_id, "allow_relogin": args.allow_relogin, "git_head": head, "checks": {n: t for n, ok, t in results}})
        print("SESSION GATE OPEN:", gate, "| session id:", session_id, "| renewals allowed:", args.allow_relogin, "| run: .venv/bin/python tools/run_session.py (replies stay OFF)")
        return 0
    gate, reply = open_gate(data_dir, results, runner, with_reply=args.with_reply)
    print("GATE OPEN:", gate, "| reply switch:", reply or "OFF (replies disabled; --with-reply for stage 2)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
