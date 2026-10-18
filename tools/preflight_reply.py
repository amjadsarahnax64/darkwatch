"""Reply preflight (P9-A): read-only, offline, no network. A GATE CONDITION: tools/open_pilot_gate.py refuses to open while any line is FAIL.

  .venv/bin/python tools/preflight_reply.py [--data-dir data] [--db data/darkwatch.db]

FAIL = the first real reply must not happen. WARN = allowed, but the owner should know (e.g. the real hidden-content structure is still
unknown: the pilot then runs stage 1 only, every real reply is refused by the fail-closed guard of D-027)."""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums import reply, selectors  # noqa: E402
from core import config, reply_variants, scheduler, site_guard  # noqa: E402

OWNER_DEFAULTS = {"REPLY_MAX_PER_HOUR": 20, "REPLY_MAX_PER_DAY": 120, "REPLY_FIRST_HOUR_MAX": 10, "REPLY_DELAY_RANGE": (5, 15),
                  "REPLY_PAUSE_EVERY": (8, 12), "REPLY_PAUSE_SECONDS": (60, 180)}


def run_checks(data_dir=None, db_path=None):
    """Returns a list of (level, text) with level in OK / WARN / FAIL."""
    data_dir = Path(data_dir) if data_dir else config.DATA_DIR
    out = []
    add = lambda level, text: out.append((level, text))  # noqa: E731
    add("OK" if reply_variants.is_approved() else "FAIL", "the four reply wordings are approved by the owner (strict true + hash)" if reply_variants.is_approved()
        else "reply wordings are NOT approved by the owner (or the hash does not match)")
    add("OK" if config.ENABLE_AUTO_REPLY is False else "FAIL", "the module constant ENABLE_AUTO_REPLY is False (the switch is the signed flag)" if config.ENABLE_AUTO_REPLY is False
        else "ENABLE_AUTO_REPLY is True in code: the switch must only be the signed REPLY_ON.flag")
    drift = [f"{k}={getattr(config, k)} (owner: {v})" for k, v in OWNER_DEFAULTS.items() if getattr(config, k) != v]
    add("OK" if not drift else "FAIL", "reply pacing and caps equal the owner decision 18 numbers" if not drift else "pacing drift: " + "; ".join(drift))
    host = site_guard.real_host()
    add("OK" if host else "FAIL", f"the only host a reply may go to is SITE_REAL_BASE_URL ({host})" if host else "SITE_REAL_BASE_URL is not set: no host to reply to")
    flag = scheduler.scan_flags(data_dir)
    add("FAIL" if flag else "OK", f"stop flag present: {flag}" if flag else "no BLOCKED.flag / KILL_*.flag")
    done = (data_dir / site_guard.DONE_FLAG).exists()
    add("FAIL" if done else "OK", "PILOT_DONE.flag exists: no further real replies" if done else "no PILOT_DONE.flag")
    sel = selectors.load()
    if reply.structure_known(sel):
        add("OK", "the real hidden-content structure is configured (positive recognition is tested in tests/test_reply.py)")
    else:
        add("WARN", "the real hidden-content structure is UNKNOWN: stage 1 only; every real reply is refused (fail closed, D-027)")
    if db_path and Path(db_path).is_file():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
        try:
            unknown = conn.execute("SELECT COUNT(*) FROM reply_claims c WHERE NOT EXISTS (SELECT 1 FROM site_interactions s WHERE s.site_id = c.site_id "
                                   "AND s.thread_id = c.thread_id AND s.action_type = 'reply')").fetchone()[0]
        except sqlite3.Error:
            unknown = 0
        finally:
            conn.close()
        add("FAIL" if unknown else "OK", f"{unknown} reply claim(s) without a recorded result: check those threads by hand first" if unknown else "no 'maybe sent' reply claims")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir")
    ap.add_argument("--db")
    args = ap.parse_args(argv)
    results = run_checks(args.data_dir, args.db)
    for level, text in results:
        print(f"[{level:4}] {text}")
    fails = sum(level == "FAIL" for level, _ in results)
    print("REPLY PREFLIGHT GREEN" if not fails else f"REPLY PREFLIGHT RED: {fails} failing check(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
