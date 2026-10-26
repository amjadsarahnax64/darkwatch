"""SUPERVISED MONITORING SESSION (D-083): a bounded, owner-attended run of the live monitor after the pilot. READ + ANALYSIS of text only; never replies.

  1. the OWNER opens a session gate:  .venv/bin/python tools/open_pilot_gate.py --session            (dry run)   then   ... --session --open
  2. then:                            .venv/bin/python tools/run_session.py [--minutes 60] [--leaks 10] [--reads 60] [--pages 1]
  .venv/bin/python tools/run_session.py --rehearsal --base-url http://127.0.0.1:8765 --data-dir DIR --db DB     # mock only (tests)

It NEVER opens the gate and never touches PILOT_DONE.flag (only the owner removes that; the session has its own SESSION_GATE_OPEN.flag / SESSION_DONE.flag).
Every limit is enforced in code and cannot exceed the owner ceilings in core/config.py (SESSION_CEILINGS):
  * --minutes  wall-clock duration (the guard raises SessionTimeUp, also in the middle of a cycle; the running analysis is cut cleanly and its leak stays queued);
  * --leaks    new leaks stored (counted from the database, so even a kill -9 cannot give the session more);
  * --reads    DOCUMENT reads (its own counter `session:<id>`; the sub-resource tripwires of D-073 apply as always);
  * --pages    list pages per cycle (newest first, never a walk back).
The normal monitor interval applies. It closes the session gate in EVERY exit path (SESSION_DONE.flag) and prints an Arabic summary with numbers from the ledger and the database."""
import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, request_budget, scheduler, session_launch, site_guard  # noqa: E402
from tools import preflight_window  # noqa: E402

OK_ENDS = ("finished:", "stopped: session time limit", "stopped: stop requested")


PLANNED_STOPS = ("PilotCapReached", "MonitorDone", "SessionTimeUp", "MonitorStop", "BudgetExhausted")      # run notes of cycles that ended on purpose (caps, time, stop request)
UNFETCHED_WHY = {"catchup_cap": "فوق سقف --catchup", "stage1_stopped": "المرحلة 1 وقفت قبلهم", "stage2_cap": "فوق الـ3 slots تبع المرحلة 2", "leak_cap": "فوق ما تبقى من سقف --leaks",
                 "abnormal_stop": "قاطع الصفحات غير الطبيعية", "retry_waiting": "فشل جلبهم وبينعاد"}


def is_clean_end(code, reason, numbers):
    """A session ends cleanly only when the monitor exited normally, the end reason is a planned one, and it is not the case that cycles failed while no list was ever read (D-112)."""
    return code in (0, None) and reason.startswith(OK_ENDS) and not (numbers.get("cycles_failed") and not numbers.get("lists_read"))


def limits(args):
    return {"minutes": args.minutes, "leaks": args.leaks, "reads": args.reads, "pages": args.pages}


def refusals(args, data_dir, session_id):
    """Reasons the session must not start (empty list = go)."""
    out = []
    real = not args.rehearsal
    for key, value in limits(args).items():
        if not 1 <= value <= config.SESSION_CEILINGS[key]:
            out.append(f"--{key} must be between 1 and {config.SESSION_CEILINGS[key]} (owner ceiling, core/config.py)")
    if not 0 <= getattr(args, "catchup", 0) <= config.WATCH_CATCHUP_CEILING:
        out.append(f"--catchup must be between 0 and {config.WATCH_CATCHUP_CEILING} (owner ceiling, core/config.py)")
    if getattr(args, "catchup", 0) and not getattr(args, "watch", False):
        out.append("--catchup works only with --watch")
    loopback = site_guard.is_loopback_host(urlparse(args.base_url or "").hostname)
    if real and loopback:
        out.append("real mode needs SITE_REAL_BASE_URL (a non-loopback host); use --rehearsal for the mock")
    if args.rehearsal and not loopback:
        out.append("--rehearsal only works against a loopback (mock) base url")
    if args.rehearsal and site_guard.gate_open(data_dir) and data_dir == config.DATA_DIR.resolve():
        out.append("--rehearsal refused: the REAL gate is open in this data dir (a rehearsal would close it); use a temp --data-dir")
    try:
        total, historical, last = site_guard.ledger_total(data_dir)
        print(f"real-site request ledger: {total} contacts so far ({historical} historical from phase 6, 2026-10-17); last: {last}")
    except site_guard.LedgerError as exc:
        if real:
            out.append(f"{exc} - run tools/backfill_real_site_ledger.py first")
        else:
            print(f"(rehearsal) {exc}")
    if real and getattr(args, "interval", None) is not None and not (args.interval >= config.REAL_MIN_INTERVAL_S):
        out.append(f"--interval {args.interval:g} s is below the real-site minimum {config.REAL_MIN_INTERVAL_S} s (core/config.py REAL_MIN_INTERVAL_S)")
    if real:
        info = site_guard.session_info(data_dir)
        if info is None:
            out.append("no open session gate (or it expired after 6 h): the owner opens it with tools/open_pilot_gate.py --session --open")
        elif site_guard.session_closed(data_dir, info["session_id"]):
            out.append(f"session {info['session_id']} already ended (SESSION_DONE.flag): the owner opens a new session gate")
    if site_guard.reply_switch_on(data_dir):
        out.append("REPLY_ON.flag is present: a supervised session never replies; remove it first")
    flag = scheduler.scan_flags(data_dir)
    if flag:
        out.append(f"stop flag present: {flag}")
    if request_budget.total_used(data_dir, f"session:{session_id}") > 0:
        out.append(f"session {session_id} already used reads: start a new session")
    if real:
        out += [f"preflight: {text}" for level, text in preflight_window.run_checks(args.db, str(data_dir), session=True, session_path=args.session_path) if level == "FAIL"]
    return out


def _db_numbers(db_path, session_id, since_epoch):
    out = {"leaks": 0, "analysed": 0, "alerts": 0, "attention": 0, "catchup": 0, "stage2": 0, "date_unreadable": 0, "date_samples": [], "stored_session": 0, "analysed_session": 0, "stored_unanalysed": 0, "cycles_failed": 0, "maintenance": 0, "cycles_ok": 0, "fail_reasons": {}, "lists_read": 0, "unfetched_last": {}, "unfetched_cycle": None, "unfetched_peak": 0, "unfetched_overflow_left": 0}
    if not Path(db_path).is_file():
        return out
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    try:
        base = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"session_baseline:{session_id}",)).fetchone()
        total = conn.execute("SELECT COUNT(*) FROM leaks WHERE origin = 'live'").fetchone()[0]
        row = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"watch_catchup_ids:{session_id}",)).fetchone()
        try:
            catchup = len(json.loads(row[0])) if row else 0
        except ValueError:
            catchup = 0
        out["catchup"] = catchup
        row3 = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"watch_date_unreadable:{session_id}",)).fetchone()
        try:
            du = json.loads(row3[0]) if row3 else {}
            out["date_unreadable"] = len(du.get("ids", []))
            out["date_samples"] = du.get("samples", [])
        except ValueError:
            pass
        row2 = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"watch_stage2:{session_id}",)).fetchone()
        try:
            out["stage2"] = len(json.loads(row2[0])) if row2 else 0
        except ValueError:
            pass
        out["leaks"] = max(0, total - int(base[0]) - catchup) if base and str(base[0]).isdigit() else 0
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(since_epoch))
        # D-107: numbers computed from the DATABASE (the leaks stored by this session's scrape runs), not from what a cycle managed to report before it was cut short
        run_rows = conn.execute("SELECT id, status, error_log FROM scrape_runs WHERE mode = 'live' AND started_at >= ?", (since,)).fetchall()
        runs = [r[0] for r in run_rows]
        for _id, status, log_text in run_rows:           # D-111: a failed run must never look like a clean one
            if status == "completed":
                out["cycles_ok"] += 1
                out["lists_read"] += 1
            elif status in ("failed", "halted_block"):
                try:
                    note = json.loads(log_text or "{}").get("note") or status
                except ValueError:
                    note = status
                if str(note).startswith("SiteMaintenance"):          # D-113: the site's own closed-board page: counted apart, not a failed read and not our failure
                    out["maintenance"] = out.get("maintenance", 0) + 1
                    continue
                if str(note).startswith(PLANNED_STOPS):           # a cap / time limit / stop request that ended the cycle on purpose is not a failed read
                    out["cycles_stopped"] = out.get("cycles_stopped", 0) + 1
                    continue
                out["cycles_failed"] += 1
                out["fail_reasons"][str(note)[:80]] = out["fail_reasons"].get(str(note)[:80], 0) + 1
        if runs:
            marks = ",".join("?" * len(runs))
            ids = [r[0] for r in conn.execute(f"SELECT DISTINCT l.id FROM leaks l JOIN raw_leaks r ON r.id = l.raw_leak_id WHERE r.scrape_run_id IN ({marks})", runs)]
            analysed = {r[0] for r in conn.execute(f"SELECT DISTINCT leak_id FROM leak_analysis WHERE leak_id IN ({','.join('?' * len(ids))})", ids)} if ids else set()
            out["stored_session"], out["analysed_session"], out["stored_unanalysed"] = len(ids), len(analysed), len(ids) - len(analysed)
        row4 = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"watch_unfetched:{session_id}",)).fetchone()
        try:
            hist = json.loads(row4[0]) if row4 else []
        except ValueError:
            hist = []
        if hist:
            last = hist[-1]
            out["unfetched_last"], out["unfetched_cycle"] = dict(last.get("reasons", {})), last.get("cycle")
            out["unfetched_peak"] = max((sum(h.get("reasons", {}).values()) for h in hist), default=0)
            overflow_row = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"watch_overflow:{session_id}",)).fetchone()
            try:
                ov = json.loads(overflow_row[0]) if overflow_row else []
            except ValueError:
                ov = []
            stored = {r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks")}
            out["unfetched_overflow_left"] = len([i for i in ov if i not in stored])
        prog = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"watch_stage1:{session_id}",)).fetchone()
        seen_done = conn.execute("SELECT 1 FROM checkpoints WHERE key = ?", (f"watch_seen:{session_id}",)).fetchone() is not None
        try:
            p1 = json.loads(prog[0]) if prog else None
        except ValueError:
            p1 = None
        if p1 and (p1.get("stopped") or not seen_done) and int(p1.get("done", 0)) < int(p1.get("planned", 0)):
            out["stage1_cut"] = f"{p1.get('done', 0)} من {p1.get('planned', 0)}" + (f" (سبب: {p1['stopped']})" if p1.get("stopped") else "")
        out["analysed"] = conn.execute("SELECT COUNT(DISTINCT leak_id) FROM leak_analysis WHERE analyzed_at >= ?", (since,)).fetchone()[0]
        out["alerts"] = conn.execute("SELECT COUNT(*) FROM alerts WHERE created_at >= ?", (since,)).fetchone()[0]
        out["attention"] = conn.execute("SELECT COUNT(*) FROM leaks WHERE needs_manual_attention = 1").fetchone()[0]
    except sqlite3.Error:
        pass
    finally:
        conn.close()
    return out


def _watch_numbers(db_path, session_id, since_epoch):
    """(rows marked as seen by the baseline cycle, live cycles recorded since the start, threads skipped by the tid guard, the tid floor). Read-only."""
    if not Path(db_path).is_file():
        return 0, 0, 0, None
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
    try:
        def value(key):
            row = conn.execute("SELECT value FROM checkpoints WHERE key = ?", (f"{key}:{session_id}",)).fetchone()
            return row[0] if row else None
        marked = len(json.loads(value("watch_seen") or "[]"))
        skipped = len(json.loads(value("watch_skipped") or "[]"))
        floor = value("watch_max_tid")
        since = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(since_epoch))
        cycles = conn.execute("SELECT COUNT(*) FROM scrape_runs WHERE mode = 'live' AND started_at >= ?", (since,)).fetchone()[0]
        return marked, cycles, skipped, floor
    except (sqlite3.Error, ValueError):
        return 0, 0, 0, None
    finally:
        conn.close()


def cycle_range(args):
    """(fewest, most) monitor cycles that fit in --minutes: the first one after 0..first_delay_max s, then one every interval +-jitter."""
    interval = max(1.0, float(args.interval) if args.interval is not None else float(config.LIVE_INTERVAL_SECONDS))
    first = float(args.first_delay_max) if args.first_delay_max is not None else float(config.MONITOR_RESTART_DELAY_MAX)
    total = args.minutes * 60.0
    fewest = 1 + max(0, int((total - first) // (interval * (1 + config.LIVE_JITTER))))
    most = 1 + int(total // (interval * (1 - config.LIVE_JITTER)))
    return fewest, most


def list_pages_line(args, per_cycle):
    if args.watch:
        return (f"list pages per cycle: {args.pages} (--watch reads exactly this many EVERY cycle, about {20 * args.pages} list rows considered; ceiling {config.SESSION_CEILINGS['pages']})  | reads per cycle without new threads: "
                f"{per_cycle} (1 session check + {args.pages} list). Pacing: every read waits 2-5 s after the previous one (rate limiter), so the list reads of a cycle are 2-5 s apart plus page load (a cycle without new threads takes "
                f"about {per_cycle * 6} s); the 24-36 min spacing between cycles does not change. Each list page answers 3xx first: one redirect hop (an extra document line, not a read) per list page")
    return f"list pages per cycle: up to {args.pages} (walks back only while a page holds no known thread)  | reads per cycle without new threads: {per_cycle} (session check + list)"


def catchup_lines(args, fewest, most, per_cycle, top):
    """D-103: what the two catch-up stages add to the plan (reads, leaks, time). Worst case = every candidate exists and every fetch is needed."""
    if not args.watch:
        return []
    c = int(getattr(args, "catchup", 0) or 0)
    s2 = config.WATCH_STAGE2_MAX_PER_CYCLE
    auto = most if 2 <= int(args.pages) < config.WATCH_AUTO_PAGES_CEILING else 0         # the automatic extra list page (only when the boundary is crossed, only with --pages >= 2)
    worst = top + args.leaks + c + s2 * (most - 1) + auto
    lines = [f"stage 1 catch-up (baseline cycle): up to {c} extra thread reads (any NOT stored thread that started within {config.WATCH_CATCHUP_MAX_AGE_DAYS} days, newest first; rows without a readable start date are never fetched); "
             f"they are stored and analysed but do NOT count against the leak cap" if c else "stage 1 catch-up: OFF (--catchup 0): the baseline marks the newest rows as seen without fetching any",
             (f"stage 1 pacing: a random {config.WATCH_CATCHUP_DELAY_S[0]}-{config.WATCH_CATCHUP_DELAY_S[1]} s pause between two catch-up thread reads on the real site (about {max(0, c - 1) * sum(config.WATCH_CATCHUP_DELAY_S) // 2} s in total for {c} threads); "
              f"stage 1 stops at the FIRST fetch or parse error (for example a page without a post: removed / permission / error page); a page that parses but looks odd (no assets, no title) does NOT stop it; the threads not tried stay unseen for stage 2" if c else "stage 1 pacing: n/a (catch-up off)"),
             f"stage 2 (later cycles): up to {s2} extra thread reads per cycle for never-seen threads below the floor that started within {config.WATCH_CATCHUP_MAX_AGE_DAYS} days; they count against the leak cap",
             f"stage 1 looks at up to {20 * args.pages} list rows (every NOT stored row that started within {config.WATCH_CATCHUP_MAX_AGE_DAYS} days is a candidate; newest start date first; no condition on the thread id); eligible rows beyond the cap stay UNSEEN and stage 2 takes them, "
             f"{s2} per cycle (they count against the leak cap). Rows that are too old or have no readable date are marked seen (the unreadable ones are counted as date_unreadable)",
             (f"automatic extra list page: with --pages {args.pages} one more list page (page {int(args.pages) + 1}) is read in a cycle ONLY when the last row of the last page read is still unseen and recent (the list may have more new rows than we read); at most one per cycle, never beyond page {config.WATCH_AUTO_PAGES_CEILING}; worst case +{auto} reads in this plan"
              if auto else "automatic extra list page: off for this plan (needs --pages 2; with --pages 1 a crossed boundary is only REPORTED as list_boundary_crossed)"),
             f"catch-up priority (never exclusion): labelled leak threads ({', '.join(config.WATCH_LEAK_PREFIXES)}) first, spam signals (a title posted twice, no replies and <= {config.WATCH_SPAM_MAX_VIEWS} views, a 'make $N in M minutes' title) only rank a thread DOWN, then more replies, more views, older account; applies to stage 1 and to the 3 stage 2 slots",
             "abnormal page: a thread page that parses but shows no css/js (after a page with assets was seen) or no title is NOT stored and ends stage 1 (a stop, not a block); evidence goes to data/block_evidence/",
             f"worst-case reads if every candidate exists and every fetch succeeds: {worst} (read cap {args.reads}; a --reads of {worst} covers it). A failed thread is retried in later cycles, 3 attempts at most, each attempt one more read that is NOT in this figure: the read cap still stops the session" + (f"  *** WARNING: above the read cap: raise --reads to at least {worst} (ceiling {config.SESSION_CEILINGS['reads']}) or the cap will stop the session ***" if worst > args.reads else "")]
    return lines


def first_cycle_line(args):
    if not args.watch:
        return "first cycle stores the newest threads at once"
    if int(getattr(args, "catchup", 0) or 0):
        return "first --watch cycle: marks the newest rows as seen AND fetches/stores up to --catchup recent not-stored threads (stage 1, see above); no other thread is fetched"
    return "first --watch cycle: marks the newest rows as seen, fetches NO thread, stores nothing"


def plan_text(args, session_id, allow_relogin):
    """The pre-run summary the owner confirms (printed before any request). Numbers: the limits come from the arguments / core.config; the read estimate is arithmetic on the code's cycle shape
    (per cycle: 1 session check + `pages` list page(s) + 1 per thread fetched), NOT a measurement of --watch on the real site."""
    fewest, most = cycle_range(args)
    per_cycle = 1 + args.pages
    base = fewest * per_cycle
    top = most * per_cycle
    mode = "WATCH" if args.watch else "SESSION"
    rows = [f"=== {mode} PLAN (nothing has been requested yet) ===", f"session id: {session_id}",
            f"duration: up to {args.minutes} min  | cycles expected: {fewest} to {most} (if the monitor did not stop within the last ~36 min on this DB; first one within {int(args.first_delay_max if args.first_delay_max is not None else config.MONITOR_RESTART_DELAY_MAX)} s, then every ~{int((args.interval if args.interval is not None else config.LIVE_INTERVAL_SECONDS) / 60)} min +-{int(config.LIVE_JITTER * 100)}%)",
            f"leak cap: {args.leaks} new leaks stored (counted across cycles; reaching it ends the session)",
            f"read cap: {args.reads} document reads (own counter; the hourly {config.READ_MAX_PER_HOUR} / daily {config.READ_MAX_PER_DAY} budget applies on top; every retry of a failed thread is a read)",
            list_pages_line(args, per_cycle),
            f"expected reads with NO new thread: {base} to {top}; each new thread adds 1 (a failed one is retried in a later cycle, 3 attempts at most); the cap above stops everything",
            *catchup_lines(args, fewest, most, per_cycle, top),
            f"expected ledger lines: about {13 * base} to {15 * (top + args.leaks + ((int(getattr(args, 'catchup', 0) or 0) + config.WATCH_STAGE2_MAX_PER_CYCLE * (most - 1)) if args.watch else 0))} "
            f"(about 13-15 per read: 181/12 and 129/10 in the first two sessions" + ("; the upper figure includes the worst-case catch-up reads)" if args.watch else ")"),
            f"re-login allowed: {allow_relogin} (0 = the session ends when the login expires)", "replies: locked (read + text analysis only)",
            "tid guard: ON in --watch (a thread id not above the highest known one is skipped and counted; an assumption from our data, not a site guarantee)" if args.watch else "tid guard: not used (not --watch)",
            first_cycle_line(args),
            "stop: Ctrl-C once (clean), or --minutes / --leaks / --reads, or any BLOCKED/KILL flag"]
    return "\n".join(rows)


def confirmed(args, input_fn=input, isatty=None):
    """Real-site run: the owner confirms the plan. `--yes` skips the question; without a terminal and without `--yes` the answer is NO."""
    if args.yes:
        return True
    tty = sys.stdin.isatty() if isatty is None else isatty
    if not tty:
        return False
    try:
        answer = input_fn("type yes to start: ")
    except SystemExit:
        raise            # SIGTERM / SIGHUP at the prompt (handler installed by confirm_or_close): NOT a "no" - the caller closes the gate
    except BaseException as exc:  # noqa: BLE001 - fail closed: EOF, Ctrl-C, an undecodable keystroke (UnicodeDecodeError with another keyboard layout), anything
        print(f"input not usable ({type(exc).__name__}): treated as NO. Type the Latin word yes (switch the keyboard to English).")
        return False
    if answer.strip().lower() != "yes":
        print("the answer was not exactly the Latin word yes: treated as NO.")
        return False
    return True


def confirm_or_close(args, data_dir, session_id, confirm=None):
    """D-103: ask for the typed yes. A SIGTERM / SIGHUP while the question is open (kill, terminal closed) CLOSES the session gate (SESSION_DONE.flag) before the process ends, so a terminated prompt
    never leaves an open gate behind. A plain "no", EOF or Ctrl-C keeps the gate open (the owner may start again within its 6 hours or close it with open_pilot_gate.py --session --close)."""
    confirm = confirm or confirmed
    if args.yes:
        return confirm(args)

    def _terminate(signum, frame):
        raise SystemExit(128 + signum)
    old = {sig: signal.signal(sig, _terminate) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        return confirm(args)
    except SystemExit:
        try:
            site_guard.close_session(data_dir, "run_session.py terminated at the confirmation prompt", session_id, {"leaks": 0, "documents": 0, "limits": limits(args)})
            print("terminated at the confirmation prompt: the session gate was closed (SESSION_DONE.flag); nothing was requested.")
        except OSError:
            print("terminated at the confirmation prompt but the gate could NOT be closed: run  .venv/bin/python tools/open_pilot_gate.py --session --close")
        raise
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def summary(args, data_dir, session_id, started, reason, exit_code):
    numbers = _db_numbers(args.db, session_id, started)
    docs = request_budget.total_used(data_dir, f"session:{session_id}")
    try:
        b = site_guard.ledger_breakdown(data_dir, phase=f"session:{session_id}")
        lines = f"سطور الـledger لهالجلسة: {b['documents']} document + {b['subresources']} طلب فرعي (css/js...)، المصائد المنطلقة: {b['tripwires']}"
    except site_guard.LedgerError:
        lines = "سطور الـledger: غير متاحة"
    elapsed = time.time() - started
    odd = []
    if exit_code not in (0, None):
        odd.append(f"المونيتور انتهى بكود {exit_code}")
    if not reason.startswith(OK_ENDS):
        odd.append(f"النهاية مش طبيعية: {reason[:120]}")
    flag = scheduler.scan_flags(data_dir)
    if flag:
        odd.append(f"فلاغ توقف: {flag}")
    if numbers.get("maintenance"):
        odd.append("الموقع تحت الصيانة (صفحة المنتدى المغلق عند الموقع نفسه): الجلسة وقفت بأمان عند أول كشف، مش حظر ومش خطأ بالكود")
    if numbers["cycles_failed"]:
        odd.append(f"دورات فاشلة: {numbers['cycles_failed']}" + (" ولا قائمة انقرت" if not numbers["lists_read"] else ""))
    if numbers["alerts"]:
        odd.append(f"تنبيهات جديدة بالجلسة: {numbers['alerts']} (راجع صفحة Alerts)")
    lim = limits(args)
    watch_line = []
    if args.watch:
        marked, cycles, skipped, floor = _watch_numbers(args.db, session_id, started)
        watch_line = [f"وضع المراقبة (watch): علّمت {marked} موضوع كمشاهد بدون جلب بالدورة الأولى؛ عدد الدورات المسجلة: {cycles}",
                      f"الـcatch-up المرحلة 1 (فوق أعلى id مخزّن، خلال {config.WATCH_CATCHUP_MAX_AGE_DAYS} أيام): انخزن {numbers.get('catchup', 0)} (ما بينعدّوا على سقف التسريبات)؛ المرحلة 2 (مواضيع جديدة تحت الأرضية بتاريخ حديث): انجلب {numbers.get('stage2', 0)}",
                      f"مواضيع ما انحكم عليها لأنه تاريخ بدايتها ناقص أو ما انقرا (ما انجلبت، date_unreadable): {numbers.get('date_unreadable', 0)}" + (f"  [أمثلة من النص: {'; '.join(numbers['date_samples'])}]" if numbers.get('date_samples') else ""),
                      f"مواضيع تجاهلها حارس الـtid (رقم موضوع مش أعلى من أعلى رقم معروف {floor}؛ ما انجلبت ولا انخزنت): {skipped}  [افتراض من بياناتنا (12 من 12)، مش ضمان من الموقع]"]
    rows = [f"الجلسة: {session_id}", f"المدة: {elapsed / 60:.1f} دقيقة من {lim['minutes']}", f"تسريبات انقرأت: {numbers['leaks']}/{lim['leaks']}",
            f"تسريبات اتحللت (صفوف تحليل جديدة): {numbers['analysed']}",
            f"محسوب من الـDB لهالجلسة: انخزن {numbers['stored_session']} (كل المراحل)، اتحلّل منها {numbers['analysed_session']}، مخزّن بدون تحليل {numbers['stored_unanalysed']}"
            + (f"  *** المرحلة 1 انقطعت بعد {numbers['stage1_cut']} ***" if numbers.get('stage1_cut') else ""),
            "مرشحين مؤهلين (غير مخزّنين وبدأوا خلال 7 أيام) ما انجلبوا: " + (
                f"بآخر دورة ({numbers['unfetched_cycle']}) {sum(numbers['unfetched_last'].values())} ({'، '.join(f'{UNFETCHED_WHY.get(k, k)} {v}' for k, v in numbers['unfetched_last'].items()) or 'ولا واحد'})؛ "
                f"أعلى رقم بدورة وحدة {numbers['unfetched_peak']}؛ لسا غير مخزّن بقائمة الانتظار (overflow) بنهاية الجلسة: {numbers['unfetched_overflow_left']}" if numbers.get('unfetched_cycle') else ("ما في بيانات: ما انقرت ولا قائمة (دورات فاشلة)" if numbers["cycles_failed"] and not numbers["lists_read"] else "ما في بيانات (الجلسة ما وصلت دورة watch)")), f"قراءات document: {docs}/{lim['reads']}", lines,
            f"دورات فاشلة: {numbers['cycles_failed']}" + (" (" + "؛ ".join(f"{k} ×{v}" for k, v in numbers["fail_reasons"].items()) + ")" if numbers["fail_reasons"] else " (ولا واحدة)")
            + f"  |  دورات ناجحة: {numbers['cycles_ok']}",
            ("الموقع تحت الصيانة (site under maintenance): صفحة المنتدى المغلق، مش حظر؛ الجلسة وقفت بأمان" if numbers.get("maintenance") else ""),
            ("ما انقرت ولا قائمة (no list was read): ما في بيانات جديدة من الموقع بهالجلسة؛ هاد مش جلسة نظيفة" if not numbers["lists_read"] else f"قوائم انقرت: {numbers['lists_read']} دورة ناجحة"),
            *watch_line, f"تنبيهات: {numbers['alerts']}", f"تسريبات تحتاج انتباه (الكل): {numbers['attention']}", "الردود: مقفلة (الجلسة قراءة وتحليل فقط)",
            "البوابة: انسكّرت (SESSION_DONE.flag؛ PILOT_DONE.flag ما انلمس)", f"سبب الإنهاء: {reason[:120]}", "أشياء غير عادية: " + ("; ".join(odd) if odd else "ما في")]
    return "\n".join(r for r in rows if r), numbers, docs


def main(argv=None, runner=subprocess.run):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rehearsal", action="store_true", help="mock only: no gate needed, refuses any non-loopback base url")
    ap.add_argument("--minutes", type=int, default=config.SESSION_DEFAULTS["minutes"])
    ap.add_argument("--leaks", type=int, default=config.SESSION_DEFAULTS["leaks"])
    ap.add_argument("--reads", type=int, default=config.SESSION_DEFAULTS["reads"])
    ap.add_argument("--pages", type=int, default=config.SESSION_DEFAULTS["pages"])
    ap.add_argument("--watch", action="store_true", help="WATCH mode: cycle every ~30 min within --minutes; the first cycle only marks the newest rows as seen (no thread fetched), later cycles store only NEW threads; "
                                                          "the leak cap counts across cycles; every guard / cap is the same")
    ap.add_argument("--catchup", type=int, default=None, help=f"WATCH only: stage 1 catch-up cap (default {config.WATCH_CATCHUP_DEFAULT}, ceiling {config.WATCH_CATCHUP_CEILING}, 0 = off): the baseline cycle also fetches up to N threads above the "
                                                          f"highest STORED thread id that started within {config.WATCH_CATCHUP_MAX_AGE_DAYS} days; they do not count against --leaks. Stage 2 (always on in --watch): up to {config.WATCH_STAGE2_MAX_PER_CYCLE} never-seen threads per later cycle below the floor with a recent start date")
    ap.add_argument("--plan", action="store_true", help="print the pre-run plan and what would be refused, then exit WITHOUT any request")
    ap.add_argument("--yes", action="store_true", help="start the real-site run without the typed confirmation of the plan")
    ap.add_argument("--allow-relogin", type=int, default=0, help="REHEARSAL only: renewals allowed; on the real site the value signed into the session gate by the owner is used")
    ap.add_argument("--data-dir")
    ap.add_argument("--db")
    ap.add_argument("--base-url")
    ap.add_argument("--no-analysis", action="store_true", help="rehearsal/tests: skip the LLM analysis step")
    ap.add_argument("--session-path")
    ap.add_argument("--notify-file")
    ap.add_argument("--interval", type=float)
    ap.add_argument("--first-delay-max", type=float)
    args = ap.parse_args(argv)
    if args.catchup is None:
        args.catchup = config.WATCH_CATCHUP_DEFAULT if args.watch else 0
    data_dir = (Path(args.data_dir) if args.data_dir else config.DATA_DIR).resolve()
    args.db = str(Path(args.db).resolve()) if args.db else str(data_dir / "darkwatch.db")
    if not args.base_url:
        if args.rehearsal:
            args.base_url = config.SITE_BASE_URL
        else:
            site_guard.real_host()                   # loads .env inside the code (the value is never printed)
            args.base_url = os.environ.get(config.SITE_REAL_BASE_URL_ENV, "")
    info = None if args.rehearsal else site_guard.session_info(data_dir)
    session_id = info["session_id"] if info else ("rehearsal" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) if args.rehearsal else "none")
    allow_now = int(info.get("allow_relogin", 0) or 0) if info else args.allow_relogin
    reasons = refusals(args, data_dir, session_id)
    if args.watch or args.plan or not args.rehearsal:
        print(plan_text(args, session_id, allow_now))
    if args.plan:
        print("would be REFUSED: " + "; ".join(reasons) if reasons else "no refusal: the run would start" + (" (after the typed confirmation)" if not args.rehearsal else ""))
        return 2 if reasons else 0
    if reasons:
        print("SESSION REFUSED:")
        for r in reasons:
            print(" -", r)
        return 2
    if not args.rehearsal and not confirm_or_close(args, data_dir, session_id):
        print("NOT CONFIRMED: nothing was requested (the session gate stays open until it expires; close it with open_pilot_gate.py --session --close if you will not run). Use --yes or type yes at the prompt.")
        return 2
    cmd = [sys.executable, "tools/run_monitor.py", "--start", "--session", session_id, "--session-max-minutes", str(args.minutes), "--session-max-leaks", str(args.leaks),
           "--session-max-reads", str(args.reads), "--session-max-pages", str(args.pages), "--session-allow-relogin", str(int(info.get("allow_relogin", 0) or 0) if info else args.allow_relogin), "--db", args.db, "--data-dir", str(data_dir), "--base-url", args.base_url]
    for flag, value in (("--session-path", args.session_path), ("--notify-file", args.notify_file), ("--interval", args.interval), ("--first-delay-max", args.first_delay_max)):
        if value is not None:
            cmd += [flag, str(value)]
    if args.watch:
        cmd += ["--session-watch", "--session-max-catchup", str(args.catchup)]
    if args.no_analysis:
        cmd.append("--no-analysis")
    started, code, reason = time.time(), None, "interrupted before the monitor ended"
    print(f"{'WATCH ' if args.watch else ''}session {session_id}: renewals allowed {int(info.get('allow_relogin', 0) or 0) if info else args.allow_relogin}; up to {args.minutes} min, {args.leaks} leaks, {args.reads} document reads, {args.pages} list page(s) per cycle; Ctrl-C stops it cleanly")

    def _terminate(signum, frame):            # kill / hangup must not skip the finally below: the session gate would stay open
        raise SystemExit(128 + signum)
    old = {sig: signal.signal(sig, _terminate) for sig in (signal.SIGTERM, signal.SIGHUP)}
    old[signal.SIGINT] = signal.signal(signal.SIGINT, signal.SIG_IGN)      # Ctrl-C reaches the monitor (same process group): IT stops cleanly; this wrapper keeps waiting and then summarises
    try:
        log_dir = data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"session-{session_id}.log"
        print("monitor output:", log_path, "(tail -f it in another terminal; the heartbeat watcher is tools/watchdog.py)")
        with open(log_path, "w", encoding="utf-8") as log:
            env = {**os.environ, "DARKWATCH_LEDGER_PHASE": f"session:{session_id}"}
            if not args.rehearsal:
                env[session_launch.ENV_NAME] = session_launch.write(data_dir, session_id)      # D-102: run_monitor refuses a real session without this record
            proc = runner(cmd, cwd=str(config.ROOT), stdout=log, stderr=subprocess.STDOUT, text=True, env=env)
        code = proc.returncode
        tail = [line for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if line.startswith("monitor ended:")]
        reason = tail[-1][len("monitor ended:"):].strip() if tail else f"no 'monitor ended' line (exit {code})"
    except BaseException as exc:  # noqa: BLE001 - whatever happens, the session gate is closed below
        reason = f"runner failed: {type(exc).__name__}"
        code = 1
    finally:
        session_launch.clear(data_dir)
        for sig, handler in old.items():
            signal.signal(sig, handler)
        text, numbers, docs = summary(args, data_dir, session_id, started, reason, code)
        try:
            site_guard.close_session(data_dir, "run_session.py ended: " + reason[:100], session_id, {"leaks": numbers["leaks"], "documents": docs, "limits": limits(args)})
        except OSError as exc:
            text += f"\nتحذير: ما قدرت أكتب SESSION_DONE.flag ({type(exc).__name__}): سكّر البوابة يدوياً (open_pilot_gate.py --session --close)"
    print(text)
    return 0 if is_clean_end(code, reason, numbers) else 1


if __name__ == "__main__":
    sys.exit(main())
