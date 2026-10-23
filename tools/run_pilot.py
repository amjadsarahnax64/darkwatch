"""The ONE safe entry for the first pilot (D-061): READ + ANALYSIS of text only. Replies stay disabled; images are not wired in.

  .venv/bin/python tools/run_pilot.py            # real pilot: the OWNER must have opened the gate first (open_pilot_gate.py --open)
  .venv/bin/python tools/run_pilot.py --rehearsal --base-url http://127.0.0.1:8765 --data-dir DIR --db DB    # mock only (tests)

It never opens the gate itself. It refuses unless: no stop flag, no PILOT_DONE.flag, the pilot counters are fresh, preflight has no FAIL, and (real mode) the signed gate
is open and not expired. It then runs `run_monitor.py --start --pilot` (newest list page only, at most PILOT_MAX_LEAKS leaks and PILOT_MAX_REQUESTS reads), and in
EVERY exit path closes the gate (PILOT_DONE.flag, gate and reply flags removed) and prints a short summary in Arabic."""
import argparse
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, db, request_budget, scheduler, site_guard  # noqa: E402
from tools import preflight_window  # noqa: E402


def refusals(args, data_dir):
    """Reasons the pilot must not start (empty list = go)."""
    out = []
    real = not args.rehearsal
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
    if real and not site_guard.gate_open(data_dir):
        out.append("the pilot gate is not open (or expired after 6 h): the owner opens it with tools/open_pilot_gate.py --open")
    if (data_dir / site_guard.DONE_FLAG).exists():
        out.append("PILOT_DONE.flag exists: the pilot already ran; the owner reviews it and removes the flag")
    flag = scheduler.scan_flags(data_dir)
    if flag:
        out.append(f"stop flag present: {flag}")
    if request_budget.total_used(data_dir, "pilot") > 0:
        out.append("the pilot read counter is not zero (a previous pilot ran): review it, then run_monitor.py --reset-pilot")
    if real:
        out += [f"preflight: {text}" for level, text in preflight_window.run_checks(args.db, str(data_dir)) if level == "FAIL"]
    return out


def breakdown_lines(data_dir):
    """The ledger counts every request a browser makes (about 15 per document read); the pilot budget counts documents only (D-072)."""
    try:
        b = site_guard.ledger_breakdown(data_dir)
    except site_guard.LedgerError:
        return []
    return [f"سطور الـledger: {b['documents']} document + {b['subresources']} طلب فرعي (css/js...) + {b['unknown_type']} بدون نوع (قديمة)؛ السقف بيعدّ الـdocument فقط (حوالي 15 سطر لكل قراءة صفحة)"]


def summary(args, data_dir, reason, exit_code):
    leaks = reads = alerts = 0
    kinds = {}
    images = 0
    if Path(args.db).is_file():
        conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute("SELECT value FROM checkpoints WHERE key = 'pilot_leaks_stored'").fetchone()
            leaks = int(row[0]) if row and str(row[0]).isdigit() else 0
            for t, n in conn.execute("SELECT alert_type, COUNT(*) FROM alerts GROUP BY alert_type"):
                kinds[t] = n
                alerts += n
            images = conn.execute("SELECT COUNT(*) FROM leak_images").fetchone()[0]
        except sqlite3.Error:
            pass
        finally:
            conn.close()
    reads = request_budget.total_used(data_dir, "pilot")
    odd = []
    if exit_code not in (0, None):
        odd.append(f"المونيتور انتهى بكود {exit_code}")
    if not reason.startswith("finished:"):
        odd.append(f"النهاية مش طبيعية: {reason[:120]}")
    flag = scheduler.scan_flags(data_dir)
    if flag:
        odd.append(f"فلاغ توقف: {flag}")
    if images:
        odd.append(f"صور بالجدول: {images} (المفروض صفر بالبايلوت الأول)")
    if kinds.get("system_block") or kinds.get("captcha_detected") or kinds.get("session_expired"):
        odd.append("في تنبيه حظر/كابتشا/جلسة: راجع التنبيهات")
    lines = [f"تسريبات انقرأت: {leaks}/{config.PILOT_MAX_LEAKS}", f"طلبات مستخدمة: {reads}/{config.PILOT_MAX_REQUESTS}",
             f"تنبيهات: {alerts}" + (f" ({', '.join(f'{k}={v}' for k, v in kinds.items())})" if kinds else ""),
             *breakdown_lines(data_dir),
             "الردود: مقفلة (البايلوت الأول قراءة وتحليل فقط)", "البوابة: انسكّرت (PILOT_DONE.flag)",
             "أشياء غير عادية: " + ("; ".join(odd) if odd else "ما في")]
    return "\n".join(lines)


def main(argv=None, runner=subprocess.run):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rehearsal", action="store_true", help="mock only: no gate needed, refuses any non-loopback base url")
    ap.add_argument("--data-dir")
    ap.add_argument("--db")
    ap.add_argument("--base-url")
    ap.add_argument("--no-analysis", action="store_true", help="rehearsal/tests: skip the LLM analysis step")
    ap.add_argument("--session-path")
    ap.add_argument("--notify-file")
    ap.add_argument("--max-cycles", type=int, default=3)
    ap.add_argument("--interval", type=float)
    ap.add_argument("--first-delay-max", type=float)
    args = ap.parse_args(argv)
    data_dir = (Path(args.data_dir) if args.data_dir else config.DATA_DIR).resolve()      # absolute: the child runs from the project root (audit LOW)
    args.db = str(Path(args.db).resolve()) if args.db else str(data_dir / "darkwatch.db")
    if not args.base_url:
        if args.rehearsal:
            args.base_url = config.SITE_BASE_URL
        else:
            site_guard.real_host()                   # loads .env inside the code (the value is never printed)
            args.base_url = os.environ.get(config.SITE_REAL_BASE_URL_ENV, "")
    reasons = refusals(args, data_dir)
    if reasons:
        print("PILOT REFUSED:")
        for r in reasons:
            print(" -", r)
        return 2
    cmd = [sys.executable, "tools/run_monitor.py", "--start", "--pilot", "--db", args.db, "--data-dir", str(data_dir), "--base-url", args.base_url,
           "--max-cycles", str(args.max_cycles)]
    for flag, value in (("--session-path", args.session_path), ("--notify-file", args.notify_file), ("--interval", args.interval), ("--first-delay-max", args.first_delay_max)):
        if value is not None:
            cmd += [flag, str(value)]
    if args.no_analysis:
        cmd.append("--no-analysis")
    code, reason = None, "interrupted before the monitor ended"

    def _terminate(signum, frame):            # kill / hangup must not skip the finally below: the gate would stay open for up to 6 h (audit Phase III M1)
        raise SystemExit(128 + signum)
    old = {sig: signal.signal(sig, _terminate) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        proc = runner(cmd, cwd=str(config.ROOT), capture_output=True, text=True)
        code = proc.returncode
        tail = [line for line in (proc.stdout or "").splitlines() if line.startswith("monitor ended:")]
        reason = tail[-1][len("monitor ended:"):].strip() if tail else f"no 'monitor ended' line (exit {code})"
    except BaseException as exc:  # noqa: BLE001 - whatever happens, the gate is closed below
        reason = f"runner failed: {type(exc).__name__}"
        code = 1
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
        site_guard.close_gate_if_open(data_dir, "run_pilot.py ended: " + reason[:100])
        if not args.rehearsal:
            site_guard.close_gate(data_dir, "run_pilot.py ended: " + reason[:100])        # real mode: PILOT_DONE.flag on every exit, even when the gate had expired
    print(summary(args, data_dir, reason, code))
    return 0 if code in (0, None) and reason.startswith("finished:") else 1


if __name__ == "__main__":
    sys.exit(main())
