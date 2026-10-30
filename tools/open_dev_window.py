"""D-114: open (or close) the DEVELOPMENT WINDOW - the owner's ONE command. NEVER run by the build on its own.

  .venv/bin/python tools/open_dev_window.py                       # DRY RUN: every check, writes NOTHING
  .venv/bin/python tools/open_dev_window.py --open                # all checks green -> signed data/DEV_WINDOW_OPEN.flag, valid up to 8 h (config.DEV_WINDOW_TTL_S)
  .venv/bin/python tools/open_dev_window.py --close               # remove the window flag
  .venv/bin/python tools/open_dev_window.py --record-acceptance   # RUN `run_acceptance --upto 13` now and, if it has no FAIL, store a signed result bound to the code hash
  .venv/bin/python tools/open_dev_window.py --status

What the window allows: the builder reads the real forum with GET only, through tools/dev_probe.py -> core/fetch.py (ledger, site lock, rate limiter, evidence capture, the global read
budget of 120 document reads/h and 1500/day). Replies, login POSTs, vision, image fetch, third-party hosts: never. A block, a maintenance page, a challenge or two consecutive 5xx
stop the window for the rest of the UTC day (data/DEV_DAY_STOP.json; BLOCKED.flag for blocks - only the owner deletes it). Checks: tags phase-1..12-done, no BLOCKED / KILL flag, SITE_REAL_BASE_URL
set, test switches unset, site lock held by claude (acquired here), acceptance green: the signed record of an earlier run when the code hash is unchanged and the tree is clean, otherwise a new run."""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import code_hash, config, site_guard  # noqa: E402
from tools import open_pilot_gate as gate  # noqa: E402


def check_acceptance(data_dir, runner):
    ok, text = code_hash.acceptance_cached(data_dir)
    if ok:
        return True, text
    ok, run_text = gate.check_acceptance(runner)
    return ok, f"{run_text} [cache: {text}]"


def run_checks(data_dir, runner=gate.run, acquire_lock=False):
    flag = gate.scheduler.scan_flags(data_dir)
    return [("env", *gate.check_env_clean()), ("tags", *gate.check_tags(runner)),
            ("flags", not flag, f"stop flag present: {flag}" if flag else "no BLOCKED / KILL flag (PILOT_DONE.flag is left as it is)"),
            ("real_url", *gate.check_real_url()), ("acceptance", *check_acceptance(data_dir, runner)), ("site_lock", *gate.check_site_lock(runner, acquire_lock))]


def main(argv=None, runner=gate.run):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--open", action="store_true")
    group.add_argument("--close", action="store_true")
    group.add_argument("--record-acceptance", action="store_true")
    group.add_argument("--status", action="store_true")
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else config.DATA_DIR
    if args.close:
        print("window closed:", site_guard.close_dev_window(data_dir))
        return 0
    if args.status:
        info, stop = site_guard.dev_window_info(data_dir), site_guard.dev_day_stop(data_dir)
        age = site_guard.flag_age_seconds(data_dir, site_guard.DEV_WINDOW_FLAG)
        print("window:", f"OPEN id={info['window_id']} age={age / 60:.0f} min (max {config.DEV_WINDOW_TTL_S // 60})" if info else "closed or expired", "| today's hard stop:", stop or "none")
        return 0
    if args.record_acceptance:
        ok, text = gate.check_acceptance(runner)
        print(("[OK] " if ok else "[FAIL] ") + text)
        if ok and code_hash.is_clean():
            code_hash.record_acceptance(data_dir, text)
            print("signed acceptance record written (bound to the code hash of this clean tree)")
            return 0
        print("nothing recorded" + ("" if code_hash.is_clean() else " (working tree is not clean)"))
        return 1
    results = run_checks(data_dir, runner, acquire_lock=args.open)
    for name, ok, text in results:
        print(f"[{'OK' if ok else 'FAIL'}] {name}: {text}")
    if not all(ok for _, ok, _ in results):
        print("WINDOW STAYS CLOSED")
        return 1
    if not args.open:
        print("all checks green (dry run: nothing written; use --open)")
        return 0
    head = runner(["git", "rev-parse", "HEAD"]).stdout.strip()
    window_id = "w" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    path = site_guard.write_signed_flag(data_dir, site_guard.DEV_WINDOW_FLAG, {"window_id": window_id, "git_head": head, "code_hash": code_hash.code_hash(), "checks": {n: t for n, ok, t in results}})
    print("DEV WINDOW OPEN:", path, "| id:", window_id, f"| valid {config.DEV_WINDOW_TTL_S // 3600} h | GET only through tools/dev_probe.py | close: --close")
    return 0


if __name__ == "__main__":
    sys.exit(main())
