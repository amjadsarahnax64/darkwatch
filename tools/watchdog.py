"""Heartbeat watchdog for a supervised session (D-084). A SEPARATE small process the owner runs in another terminal. READ-ONLY: it never touches the site, the monitor,
the database (opened read-only) or any flag; it only reads the monitor heartbeat and, when the monitor should be running but is silent, sends ONE Discord alert
(through core/discord_notify, rate-limited by a cooldown kept in data/watchdog_state.json) and writes a local line to data/logs/watchdog.log.

  .venv/bin/python tools/watchdog.py --db data/darkwatch.db                      # loop: check every --interval s (default 60); Ctrl-C ends it
  .venv/bin/python tools/watchdog.py --db data/darkwatch.db --once               # one check, exit code 0 ok / 1 alert condition
  .venv/bin/python tools/watchdog.py --db data/darkwatch.db --once --dry-run     # prints what it WOULD do: no Discord, no state file, no log line

"Expected to run" = a signed gate flag is open (session gate or pilot gate). Alert when the heartbeat (checkpoint `monitor_heartbeat`, refreshed every few seconds by a live
monitor, even while it waits for the next cycle) is older than --stale-minutes (default 10), counted from the later of the heartbeat and the moment the gate was opened
(so a gate opened a minute ago and a monitor not started yet is not an alarm). Not expected = no alert, ever."""
import argparse
import calendar
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, discord_notify, scheduler, site_guard  # noqa: E402

STATE_NAME = "watchdog_state.json"


def heartbeat(db_path):
    """Epoch seconds of the last monitor heartbeat, or None (no database / no checkpoint)."""
    if not Path(db_path).is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute("SELECT value FROM checkpoints WHERE key = 'monitor_heartbeat'").fetchone()
        finally:
            conn.close()
        return float(row[0]) if row else None
    except (sqlite3.Error, ValueError, TypeError):
        return None


def gate_opened_at(data_dir):
    """Epoch seconds of the open gate (session gate first, else pilot gate) or None when no gate is open."""
    for name, is_open in ((site_guard.SESSION_GATE_FLAG, site_guard.session_flag_open), (site_guard.GATE_FLAG, site_guard.gate_open)):
        if is_open(data_dir):
            age = site_guard.flag_age_seconds(data_dir, name)
            if age is not None:
                return time.time() - age
    return None


def check(data_dir, db_path, stale_s, now=None):
    """-> (status, text): status in idle | waiting | ok | stale."""
    now = time.time() if now is None else now
    opened = gate_opened_at(data_dir)
    if opened is None:
        return "idle", "no session / pilot gate is open: the monitor is not expected to run"
    beat = heartbeat(db_path)
    running = scheduler.lock_held(data_dir)
    reference = max(x for x in (beat, opened) if x is not None)
    silent = now - reference
    if silent <= stale_s:
        return ("ok" if beat is not None and beat >= opened - 1 else "waiting"), (
            f"heartbeat {now - beat:.0f}s ago, monitor lock {'held' if running else 'NOT held'}" if beat is not None else f"gate open {now - opened:.0f}s, no heartbeat yet")
    what = "no heartbeat at all since the gate was opened" if beat is None or beat < opened - 1 else f"last heartbeat {now - beat:.0f}s ago"
    return "stale", f"the monitor should be running but is silent: {what} (limit {stale_s:.0f}s); monitor lock {'held (hung?)' if running else 'NOT held (process gone: killed or crashed?)'}"


def run_once(data_dir, db_path, stale_minutes=10.0, cooldown_minutes=15.0, dry_run=False, notify=None, now=None):
    """One check. Returns (status, text, alerted)."""
    data_dir = Path(data_dir)
    now = time.time() if now is None else now
    status, text = check(data_dir, db_path, stale_minutes * 60, now)
    alerted = False
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    if status == "stale":
        state_path = data_dir / STATE_NAME
        try:
            last = float(json.loads(state_path.read_text(encoding="utf-8")).get("last_alert", 0))
        except (OSError, ValueError, TypeError):
            last = 0.0
        if dry_run:
            text += " | DRY RUN: would send a Discord alert" + (" (cooldown active: would stay quiet)" if now - last < cooldown_minutes * 60 else "")
        elif now - last >= cooldown_minutes * 60:
            message = discord_notify.format_alert("CRITICAL", "monitor heartbeat lost", site=discord_notify.SITE_NAME, reason=text[:300])
            ok = (notify or discord_notify.send_alert)(message)
            alerted = ok is not False
            try:
                state_path.write_text(json.dumps({"last_alert": now, "delivered": bool(alerted)}), encoding="utf-8")
            except OSError:                       # audit LOW: a state-file problem must never kill the watchdog (it would be a silent false negative)
                text += " | (could not write the cooldown file)"
            text += " | Discord alert " + ("sent" if alerted else "NOT delivered")
        else:
            text += f" | alert suppressed (cooldown {cooldown_minutes:.0f} min)"
    if not dry_run:
        log_dir = data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "watchdog.log", "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {status} {text}\n")
    return status, text, alerted


def main(argv=None, notify=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default=str(config.DATA_DIR / "darkwatch.db"))
    ap.add_argument("--data-dir")
    ap.add_argument("--stale-minutes", type=float, default=10.0)
    ap.add_argument("--cooldown-minutes", type=float, default=15.0, help="minimum time between two Discord alerts")
    ap.add_argument("--interval", type=float, default=60.0)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="print only: no Discord, no state file, no log line")
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else Path(args.db).parent
    try:
        while True:
            status, text, _ = run_once(data_dir, args.db, args.stale_minutes, args.cooldown_minutes, args.dry_run, notify)
            print(f"{time.strftime('%H:%M:%S')} [{status}] {text}", flush=True)
            if args.once:
                return 1 if status == "stale" else 0
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
