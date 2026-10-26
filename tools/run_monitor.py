"""Live Monitor control. NOTHING starts by itself: you start and stop it with explicit commands.

  .venv/bin/python tools/run_monitor.py --start                 run in this terminal (Ctrl-C stops it cleanly)
  .venv/bin/python tools/run_monitor.py --start --background    run detached (log: data/logs/monitor.log)
  .venv/bin/python tools/run_monitor.py --stop                  ask the running monitor to stop (SIGTERM, waits)
  .venv/bin/python tools/run_monitor.py --stop --force          kill -9 it (only if it ignores --stop)
  .venv/bin/python tools/run_monitor.py --status                is it running, last/next cycle, budget used

Defaults to the LOCAL MOCK (config.SITE_BASE_URL); a real host is refused by the site guard unless the pilot gate is open.
Options: --with-backfill [--backfill-max-pages N]  use the remaining read budget for backfill slices (off by default)
         --with-replies  also run the reply queue (mock only; on a real site the reply guards refuse anyway)
Any block / 403 / 429 / CAPTCHA, BLOCKED.flag or data/KILL_*.flag stops everything at once with a Discord alert; no retry.
"""
import argparse
import json
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums import auth, reply, selectors  # noqa: E402
from core import session_launch, live_monitor, relogin, llm_client, block_detector, config, db, dedup, fetch, leak_analyzer, palestine_pipeline, rate_limiter, request_budget, scheduler, site_guard, watchlist  # noqa: E402
from core import backfill_eta, palestine_notify  # noqa: E402
from core import monitor_cycle  # noqa: E402
from core.monitor_cycle import make_cycle  # noqa: E402
from tools import run_backfill  # noqa: E402


def pid_info(data_dir):
    path = Path(data_dir) / scheduler.PID_NAME
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def is_our_process(pid):
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
        return b"run_monitor.py" in cmd and b"--start" in cmd
    except OSError:
        return False


def file_notifier(path):
    def notify(message):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(message + "\n")
    return notify


def cmd_status(args):
    data_dir = Path(args.data_dir)
    held = scheduler.lock_held(data_dir)
    info = pid_info(data_dir)
    print("running:", "YES" if held else "no", f"(pid {info['pid']})" if held and info else "")
    if info and not held:
        print("note: a stale pid file was left by a crashed run; it is harmless and is replaced at the next start")
    if Path(args.db).is_file():
        conn = db.connect(args.db)
        state = scheduler.read_state(conn, data_dir)
        used_h, used_d = request_budget.usage(data_dir)
        print(f"last cycle: {state['last_cycle_at'] or '-'}   next cycle: {state['next_cycle_at'] or '-'}   cycles: {state['cycles']}")
        print(f"last error: {state['last_error'] or '-'}   stop reason: {state['stop_reason'] or '-'}")
        print(f"reads used: {used_h}/{config.READ_MAX_PER_HOUR} in the last hour, {used_d}/{config.READ_MAX_PER_DAY} in the last 24 h")
        print("backfill:", backfill_eta.describe(backfill_eta.estimate(conn)))
        p_leaks, p_reads, p_done = pilot_state(args, data_dir)
        if p_leaks or p_reads or p_done:
            print(f"pilot: {p_leaks}/{config.PILOT_MAX_LEAKS} leaks, {p_reads}/{config.PILOT_MAX_REQUESTS} reads" + (" - FINISHED" if p_done else ""))
        real = site_guard.real_site_summary(data_dir)
        if real["available"]:
            print(f"real-site contacts: {real['historical']} historical (phase 6) + pilot/session document reads {real['pilot_documents']}/{real['pilot_cap']} (pilot counter) ; "
                  f"ledger lines since then {real['requests']} = {real['documents']} document + {real['subresources']} sub-resource ({'inferred' if real['inferred'] else 'typed'}), tripwires {real['tripwires']}")
        else:
            real_n, _real_last = request_budget.count_real(data_dir)
            print(f"requests to a REAL (non-loopback) host recorded by the site layer: {real_n} (ledger unavailable)")
        by_type = request_budget.count_real_by_type(data_dir)
        if by_type:
            print(f"  by resource type: {by_type} (document reads are the unit of the caps; the rest are sub-resources a browser loads with a page)")
        last = site_guard.last_session(data_dir)
        if last:
            print(f"last supervised session: {last.get('session_id')} closed {last.get('closed_at')} - {str(last.get('reason'))[:100]} - {last.get('summary')}")
    flag = scheduler.scan_flags(data_dir)
    if flag:
        print("STOP FLAG PRESENT:", flag)
    return 0


def pilot_state(args, data_dir):
    """(leaks stored, reads used, finished?) of the pilot, read-only."""
    from core import checkpoints, request_budget
    leaks, done = 0, False
    path = Path(args.db)
    if path.is_file():
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute("SELECT value FROM checkpoints WHERE key = 'pilot_leaks_stored'").fetchone()
            leaks = int(row[0]) if row and str(row[0]).isdigit() else 0
            done = conn.execute("SELECT 1 FROM checkpoints WHERE key = 'pilot_done'").fetchone() is not None
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    return leaks, request_budget.total_used(data_dir, "pilot"), done


def cmd_reset_pilot(args):
    from core import request_budget
    data_dir = Path(args.data_dir)
    if scheduler.lock_held(data_dir):
        print("REFUSED: stop the monitor first")
        return 2
    request_budget.reset_total(data_dir, "pilot")
    conn = db.connect(args.db)
    with conn:
        conn.execute("DELETE FROM checkpoints WHERE key IN ('pilot_leaks_stored', 'pilot_done')")
    from core import checkpoints
    checkpoints.set(conn, "pilot_baseline", conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0])
    print("pilot counters cleared (the stored leaks stay)")
    return 0


def cmd_stop(args):
    data_dir = Path(args.data_dir)
    info = pid_info(data_dir)
    if not scheduler.lock_held(data_dir):
        print("the monitor is not running" + (" (stale pid file ignored)" if info else ""))
        return 0
    if not info or not is_our_process(info["pid"]):
        print("the lock is held but the pid file does not match a monitor process: refusing to signal anything")
        return 2
    os.kill(info["pid"], signal.SIGKILL if args.force else signal.SIGTERM)
    deadline = time.time() + (10 if args.force else 60)
    while time.time() < deadline and scheduler.lock_held(data_dir):
        time.sleep(0.5)
    if scheduler.lock_held(data_dir):
        print("still running after the wait; try --stop --force")
        return 1
    print("stopped")
    return 0


def start_background(args):
    if scheduler.lock_held(args.data_dir):
        print("REFUSED: a monitor is already running")
        return 2
    log_dir = Path(args.data_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(Path(__file__).resolve()), "--start"] + [a for a in sys.argv[1:] if a not in ("--start", "--background")]
    with open(log_dir / "monitor.log", "ab") as log:
        subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True, cwd=config.ROOT)
    for _ in range(40):
        time.sleep(0.25)
        if scheduler.lock_held(args.data_dir):
            print(f"monitor started in the background (pid file: {Path(args.data_dir) / scheduler.PID_NAME}, log: {log_dir / 'monitor.log'})")
            return 0
    print("the monitor did not start; see", log_dir / "monitor.log")
    return 1


def process_new_factory(args, data_dir):
    """Preliminary analysis of everything un-analysed (re-queues itself if the proxy is down), then - mock/pilot only - replies,
    the full pass on revealed leaks and the Palestine pipeline."""
    def process_new(conn, new_ids):
        try:
            palestine_notify.renotify_pending(conn, data_dir=data_dir)      # D-109: pushes deferred by analysis-only mode go out now (once, under the usual caps)
        except Exception:  # noqa: BLE001 - never stops the cycle
            pass
        entries = watchlist.load_entries(conn)
        done = leak_analyzer.run_preliminary(conn, entries, data_dir=data_dir).analyzed
        if args.with_replies:
            loopback = site_guard.is_loopback_host(urlparse(args.base_url).hostname)
            sel = {**selectors.load(), **(selectors.MOCK_REPLY_STRUCTURE if loopback else {})}
            summary = None
            with fetch.BrowserSession(args.session_path or auth.session_path()) as session:
                summary = reply.run_reply_queue(conn, reply.HttpReplySender(session, sel=sel, data_dir=data_dir), sel=sel, data_dir=data_dir,
                                                max_replies=5)
            leak_analyzer.run_full(conn, entries, data_dir=data_dir)
        palestine_pipeline.run_pending(conn, data_dir=data_dir)
        return done
    return process_new


def build_session_limits(args, baseline, loopback):
    """The limits dict of a supervised session (D-107: a REAL host gets the random 8-20 s pause between stage 1 thread reads, the mock none)."""
    return {"max_leaks": args.session_max_leaks, "max_pages": args.session_max_pages, "baseline": int(baseline), "id": args.session, "watch": bool(args.session_watch),
            "catchup": args.session_max_catchup if args.session_watch else 0, "catchup_delay": (0, 0) if loopback else config.WATCH_CATCHUP_DELAY_S}


def cmd_start(args):
    data_dir = Path(args.data_dir)
    if not 0 <= (args.session_max_catchup or 0) <= config.WATCH_CATCHUP_CEILING:
        print(f"REFUSED: --session-max-catchup must be between 0 and {config.WATCH_CATCHUP_CEILING} (owner ceiling in core/config.py)")
        return 2
    if args.session and not site_guard.is_loopback_host(urlparse(args.base_url).hostname) and not session_launch.verify(data_dir, args.session):
        print("REFUSED: a real session must be started by tools/run_session.py (it shows the plan and asks for the typed yes); run_monitor --session was called directly")
        return 2
    if args.with_backfill and not site_guard.is_loopback_host(urlparse(args.base_url).hostname):
        print("REFUSED: the old backfill is FORBIDDEN on the real site until an abnormal-page breaker exists (D-110)")
        return 2
    if args.interval is not None and not (args.interval >= config.REAL_MIN_INTERVAL_S) and not site_guard.is_loopback_host(urlparse(args.base_url).hostname):
        print(f"REFUSED: --interval {args.interval:g} s is below the real-site minimum {config.REAL_MIN_INTERVAL_S} s (core/config.py REAL_MIN_INTERVAL_S)")
        return 2
    if args.background:
        return start_background(args)
    if args.session and not site_guard.is_loopback_host(urlparse(args.base_url).hostname):
        info = site_guard.session_info(data_dir)                         # D-086 audit H1: the session must be declared BEFORE the first guard check, or the session gate can never open
        if info is not None and info["session_id"] == args.session:
            site_guard.activate_session(args.session)
    try:
        block_detector.guard_startup(data_dir)
        site_guard.check_url_allowed(args.base_url + "/", "GET", data_dir=data_dir)
    except (block_detector.BlockedError, site_guard.RealSiteRefused) as exc:
        print("REFUSED:", type(exc).__name__)
        return 2
    flag = scheduler.scan_flags(data_dir)
    if flag:
        print("REFUSED: stop flag present:", flag)
        return 2
    loopback = site_guard.is_loopback_host(urlparse(args.base_url).hostname)
    if args.pilot:
        args.with_backfill = args.with_replies = False  # stage 1 of the pilot: store + read only
        leaks_done, reads_used, finished = pilot_state(args, data_dir)
        if finished or leaks_done >= config.PILOT_MAX_LEAKS or reads_used >= config.PILOT_MAX_REQUESTS:
            print(f"REFUSED: the pilot is finished ({leaks_done} leaks, {reads_used} reads); review it, then --reset-pilot")
            return 2
    allow_relogin = 0
    session_limits, deadline, cap, cap_kind = None, None, (config.PILOT_MAX_REQUESTS if args.pilot else None), "pilot"
    if args.session:
        if args.pilot:
            print("REFUSED: --session and --pilot are different modes")
            return 2
        args.with_backfill = args.with_replies = False                      # a supervised session reads and analyses; it never replies or backfills
        for name, key in (("session_max_minutes", "minutes"), ("session_max_leaks", "leaks"), ("session_max_reads", "reads"), ("session_max_pages", "pages")):
            if getattr(args, name) is None:
                setattr(args, name, config.SESSION_DEFAULTS[key])
            if not 1 <= getattr(args, name) <= config.SESSION_CEILINGS[key]:
                print(f"REFUSED: --{name.replace('_', '-')} must be between 1 and {config.SESSION_CEILINGS[key]} (owner ceiling in core/config.py)")
                return 2
        os.environ["DARKWATCH_LEDGER_PHASE"] = f"session:{args.session}"      # every real-site ledger line of this session carries its id
        cap, cap_kind = args.session_max_reads, f"session:{args.session}"
        info = site_guard.session_info(data_dir)
        if not loopback and (info is None or info["session_id"] != args.session):
            print("REFUSED: no open session gate for this session id (the owner opens it with tools/open_pilot_gate.py --session --open)")
            return 2
        allow_relogin = max(0, min(int(args.session_allow_relogin or 0), config.RELOGIN_MAX_PER_SESSION))
        if info is not None and info["session_id"] == args.session:
            allow_relogin = min(allow_relogin, int(info.get("allow_relogin", 0) or 0))      # the owner's signed value is the ceiling
        site_guard.activate_session(args.session)                                          # D-086: only THIS process may use the session gate
    rate_limiter.configure(data_dir, scale=float(os.environ.get("ACCEPT_DELAY_SCALE", "1.0")) if loopback else 1.0, pilot_cap=cap, cap_kind=cap_kind)
    db.migrate_if_needed(args.db)
    conn = db.connect(args.db)
    site_id = dedup.ensure_site(conn, base_url=args.base_url)
    if args.session:
        from core import checkpoints, request_budget
        sid = args.session
        baseline = checkpoints.get(conn, f"session_baseline:{sid}")
        if baseline is None:                                                  # the first start of this session; a restart keeps its baseline AND its start time (no extra time)
            baseline = conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0]
            checkpoints.set(conn, f"session_baseline:{sid}", baseline)
            checkpoints.set(conn, "monitor_failures", 0)          # D-112 audit M3: a new session starts with a clean failure count (the previous session's failed cycles must not shorten this one)
            checkpoints.set(conn, f"session_started:{sid}", f"{time.time():.0f}")
        started = float(checkpoints.get(conn, f"session_started:{sid}", time.time()))
        deadline = started + args.session_max_minutes * 60
        used = request_budget.total_used(data_dir, cap_kind)
        stored = max(0, conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0] - int(baseline) - len(monitor_cycle.catchup_ids(conn, sid)))      # stage 1 catch-up leaks do not count against --leaks
        if site_guard.session_closed(data_dir, sid) or used >= args.session_max_reads or stored >= args.session_max_leaks or time.time() >= deadline:
            print(f"REFUSED: session {sid} is finished ({stored} leaks, {used} reads, or its time is over)")
            return 2
        if checkpoints.get(conn, f"watch_seen:{sid}") is not None and not args.session_watch:
            print(f"REFUSED: session {sid} was started with --watch (its seen-list exists): restart it with --session-watch, or the seen threads would be fetched as new")
            return 2
        session_limits = build_session_limits(args, baseline, loopback)
    session_path = args.session_path or auth.session_path()
    probe = policy = None
    if session_limits is not None:
        probe = relogin.ExpiryProbe(selectors.load(), data_dir, args.session)
        policy = relogin.ReloginPolicy(data_dir, args.session, allow_relogin, session_reads_cap=args.session_max_reads)
    notifier = file_notifier(args.notify_file) if args.notify_file else None  # None = the normal Discord alert

    def cycle(guard):
        llm_client.INTERRUPT = guard  # a hung LLM call must not delay --stop or a KILL flag (L4-07)
        strict = block_detector.BlockMonitor(data_dir=data_dir, db_path=args.db, notify=notifier, detector=block_detector.BlockDetector(status_streak_limit=0), expiry_probe=probe)
        if session_limits is None:
            auth.ensure_session(session_path, base_url=args.base_url, data_dir=data_dir, monitor=strict, notify=notifier)
        else:       # D-086: a supervised session checks the session at the boundary and renews / ends it by the owner's rules (B + C)
            try:
                note = relogin.ensure_session_supervised(session_path, policy=policy, probe=probe, base_url=args.base_url, data_dir=data_dir, monitor=strict,
                                                         sel=selectors.load(), db_path=args.db, notify=notifier)
                logging.getLogger("darkwatch.session").info("session check: %s", note)
            except auth.LoginNeedsManual as exc:
                raise live_monitor.SessionLost(f"login needs the owner ({exc})") from None
        with fetch.BrowserSession(session_path) as session:
            list_source, thread_source = run_backfill.make_sources(session, args.base_url, args.list_path, data_dir=data_dir, monitor=strict)
            return make_cycle(conn, site_id, list_source, thread_source, data_dir=data_dir, process_new=None if args.no_analysis else process_new_factory(args, data_dir),
                              with_backfill=args.with_backfill, backfill_max_pages=args.backfill_max_pages, pilot=args.pilot, session=session_limits)(guard)
    import logging
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(name)s: %(message)s", force=True)  # background: stdout is data/logs/monitor.log (L4-12)
    mon = scheduler.Monitor(data_dir, conn, cycle, interval=args.interval, notify=notifier, first_delay_max=args.first_delay_max, deadline=deadline)
    mon.install_signal_handlers()
    try:
        reason = mon.run(max_cycles=args.max_cycles)
    except scheduler.AlreadyRunning as exc:
        print("REFUSED:", exc)
        return 2
    finally:
        llm_client.INTERRUPT = None  # never leave a stale guard behind (auditor LOW-1)
    if args.pilot and reason.startswith("finished:"):
        site_guard.close_gate_if_open(data_dir, reason)  # the pilot ended (leak cap or read cap): PILOT_DONE.flag, gate and reply switch gone
    if args.session:
        site_guard.close_session(data_dir, reason, args.session)             # idempotent; run_session.py also closes it
    print("monitor ended:", reason)
    return 0 if not reason.startswith("stopped: ") or "stop requested" in reason or "session time limit" in reason else 3


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = ap.add_mutually_exclusive_group()
    action.add_argument("--start", action="store_true")
    action.add_argument("--stop", action="store_true")
    action.add_argument("--status", action="store_true")
    ap.add_argument("--background", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--db", default=str(db.DB_PATH))
    ap.add_argument("--data-dir")
    ap.add_argument("--base-url", default=config.SITE_BASE_URL)
    ap.add_argument("--list-path", default=run_backfill.LIST_PATH)
    ap.add_argument("--session-path")
    ap.add_argument("--interval", type=float, help="base interval in seconds (default 1800)")
    ap.add_argument("--max-cycles", type=int, help="testing: stop after N cycles")
    ap.add_argument("--with-backfill", action="store_true")
    ap.add_argument("--backfill-max-pages", type=int)
    ap.add_argument("--with-replies", action="store_true")
    ap.add_argument("--no-analysis", action="store_true", help="skip every LLM step (store only); for tests and for running while the proxy is down")
    ap.add_argument("--first-delay-max", type=float, help="seconds; the random delay before the first cycle after a start (default 300)")
    ap.add_argument("--pilot", action="store_true",
                    help=f"PILOT mode: newest list page only, at most {config.PILOT_MAX_LEAKS} leaks and {config.PILOT_MAX_REQUESTS} reads in total, "
                         "no walk back, no backfill, no replies; ends by itself when a cap is reached")
    ap.add_argument("--session", metavar="ID", help="SUPERVISED SESSION mode (started by tools/run_session.py): limits below, own document-read counter, closes the session gate at the end")
    ap.add_argument("--session-max-minutes", type=int)
    ap.add_argument("--session-max-leaks", type=int)
    ap.add_argument("--session-max-reads", type=int)
    ap.add_argument("--session-max-pages", type=int)
    ap.add_argument("--session-max-catchup", type=int, default=0, help="WATCH sessions: stage 1 catch-up cap (threads above the highest stored id, started within the age window, fetched by the baseline cycle); 0 = off")
    ap.add_argument("--session-watch", action="store_true", help="WATCH session: the first cycle only marks the newest rows as seen (no thread fetched), later cycles store only new threads")
    ap.add_argument("--session-allow-relogin", type=int, default=0, help="renewals allowed for this session (the signed session gate's value wins on the real site; ceiling core/config.py RELOGIN_MAX_PER_SESSION)")
    ap.add_argument("--reset-pilot", action="store_true", help="clear the pilot counters (owner only, after reviewing the pilot)")
    ap.add_argument("--notify-file", help="testing only: append alerts to this file instead of sending them to Discord")
    args = ap.parse_args(argv)
    args.data_dir = args.data_dir or str(Path(args.db).parent)
    if args.status:
        return cmd_status(args)
    if args.reset_pilot:
        return cmd_reset_pilot(args)
    if args.stop:
        return cmd_stop(args)
    if args.start:
        return cmd_start(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
