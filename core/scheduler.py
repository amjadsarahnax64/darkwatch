"""The monitor loop: a polite, crash-safe scheduler for the Live Monitor (+ optional backfill slices).

Rules (owner, phase 12):
* started and stopped ONLY by explicit commands (tools/run_monitor.py --start / --stop); it never starts itself;
* a kernel file lock (flock on data/monitor.lock) allows ONE monitor; the lock vanishes with the process, so kill -9 or a
  power cut leaves nothing stale; a pid file is only informative;
* all state lives in the database (checkpoints) and the request budget file, so a restart resumes: ONE cycle after a random
  0-300 s delay, never a burst of missed cycles; wall-clock jumps are sanitised; waits use the monotonic clock;
* before every cycle, and (through `guard`) before every request: BLOCKED.flag or ANY data/KILL_*.flag stops everything at
  once with a Discord alert; a block / 403 / 429 / CAPTCHA (BlockedError) stops everything, no automatic retry;
* the hourly / daily read budget is enforced in the limiter (core.request_budget); live goes first, backfill only gets the
  remainder (keeps BACKFILL_HOURLY_RESERVE requests for live) in slices of BACKFILL_SLICE_REQUESTS.
"""
import fcntl
import logging
import glob
import json
import os
import sqlite3
import random
import signal
import time
from datetime import datetime, timezone
from pathlib import Path

from core import checkpoints, config, discord_notify
from core.block_detector import SiteMaintenance, BlockedError, KillFlagError
from core.live_monitor import FATAL, MonitorDone, MonitorStop, SessionExpired, SessionTimeUp, mark_stale_runs
from core.request_budget import BudgetExhausted, PilotCapReached
from core.site_guard import RealSiteRefused

log = logging.getLogger("darkwatch.monitor")
LOCK_NAME, PID_NAME = "monitor.lock", "monitor.pid"
STEP_SECONDS = 5  # the longest uninterrupted sleep: flags and stop requests are noticed within this time
KEYS = ("monitor_running", "monitor_heartbeat", "monitor_started_at", "monitor_last_cycle_at", "monitor_next_cycle_at",
        "monitor_last_error", "monitor_last_result", "monitor_cycles", "monitor_failures", "monitor_stop_reason")


class AlreadyRunning(RuntimeError):
    pass


def scan_flags(data_dir):
    """Name of the first stop flag found (BLOCKED.flag or any KILL_*.flag), else None."""
    data_dir = Path(data_dir)
    if (data_dir / "BLOCKED.flag").exists():
        return "BLOCKED.flag"
    hits = sorted(glob.glob(str(data_dir / "KILL_*.flag")))
    return os.path.basename(hits[0]) if hits else None


def lock_held(data_dir):
    """True if some process holds the monitor lock (read-only probe; never creates the file)."""
    path = Path(data_dir) / LOCK_NAME
    if not path.exists():
        return False
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def _num(value):
    """A finite float or None (garbage / nan / inf in a checkpoint never crashes anything)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def next_delay(rng=random, interval=None, jitter=None):
    interval = config.LIVE_INTERVAL_SECONDS if interval is None else interval
    jitter = config.LIVE_JITTER if jitter is None else jitter
    return interval * (1 + rng.uniform(-jitter, jitter))


def sanitize_next(persisted, now, rng=random, interval=None, jitter=None, first_delay_max=None):
    """When the next cycle is due after a (re)start. Missing or past (we were off): ONE cycle after a random short delay -
    never several missed cycles. Absurdly far in the future (the clock went back): one regular interval from now."""
    interval = config.LIVE_INTERVAL_SECONDS if interval is None else interval
    jitter = config.LIVE_JITTER if jitter is None else jitter
    delay_max = config.MONITOR_RESTART_DELAY_MAX if first_delay_max is None else first_delay_max
    if persisted is None or persisted <= now:
        return now + rng.uniform(0, delay_max)
    if persisted > now + interval * (1 + jitter) * 1.5:
        return now + next_delay(rng, interval, jitter)
    return persisted


class Monitor:
    def __init__(self, data_dir, conn, cycle_fn, *, clock=time.time, mono=time.monotonic, sleep=time.sleep, rng=random,
                 notify=None, interval=None, jitter=None, failure_limit=None, backoff_minutes=None, first_delay_max=None, deadline=None):
        self.data_dir, self.conn, self.cycle_fn = Path(data_dir), conn, cycle_fn
        self.clock, self.mono, self.sleep, self.rng = clock, mono, sleep, rng
        self.notify = notify or discord_notify.send_alert
        self.interval = config.LIVE_INTERVAL_SECONDS if interval is None else interval
        self.jitter = config.LIVE_JITTER if jitter is None else jitter
        self.failure_limit = config.MONITOR_FAILURE_LIMIT if failure_limit is None else failure_limit
        self.backoff = config.MONITOR_BACKOFF_MINUTES if backoff_minutes is None else backoff_minutes
        self.first_delay_max = first_delay_max
        self.stop_requested = False
        self.deadline = deadline          # D-083: wall-clock time (epoch s) after which the guard raises SessionTimeUp; None = no limit
        self._lock_fd = None

    # ---------------------------------------------------------------- state (database) ---------------------------------
    def _set(self, key, value):
        """State write. A failing state database (disk full, locked for ever, read-only) must not kill the monitor silently (L4-04):
        a single failure is tolerated, the third in a row ends the monitor with an alert (MonitorStop)."""
        try:
            checkpoints.set(self.conn, key, value)
            self._state_errors = 0
        except sqlite3.Error as exc:
            self._state_errors = getattr(self, "_state_errors", 0) + 1
            if self._state_errors >= 3:
                raise MonitorStop(f"state database not writable ({type(exc).__name__}: {str(exc)[:80]})") from None

    def _get(self, key, default=None):
        return checkpoints.get(self.conn, key, default)

    def heartbeat(self):
        self._set("monitor_heartbeat", f"{self.clock():.0f}")

    def guard(self):
        """Called before every cycle and every request: a stop flag or a stop request ends everything NOW. Also keeps the heartbeat alive during a long cycle (audit M2)."""
        now = self.clock()
        if now - getattr(self, "_last_beat", 0.0) >= 5.0:
            self._last_beat = now
            try:
                self.heartbeat()
            except Exception:  # noqa: BLE001 - a heartbeat problem never stops a request
                pass
        flag = scan_flags(self.data_dir)
        if flag:
            raise MonitorStop(f"{flag} exists")
        if self.stop_requested:
            raise MonitorStop("stop requested")
        if self.deadline is not None and self.clock() >= self.deadline:
            raise SessionTimeUp("session time limit reached")
        if self._lock_fd is not None:
            try:
                same = os.stat(self.data_dir / LOCK_NAME).st_ino == os.fstat(self._lock_fd).st_ino
            except OSError:
                same = False
            if not same:  # somebody deleted or replaced monitor.lock: a second monitor could now start, so this one ends
                raise MonitorStop("monitor.lock was removed")

    # ---------------------------------------------------------------- lock / signals -----------------------------------
    def acquire(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(5):
            fd = os.open(self.data_dir / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                raise AlreadyRunning("another monitor is running (data/monitor.lock is held)") from None
            try:
                if os.stat(self.data_dir / LOCK_NAME).st_ino == os.fstat(fd).st_ino:
                    break
            except OSError:
                pass
            os.close(fd)  # the file was replaced between open and flock: lock the new one
        else:
            raise AlreadyRunning("could not lock data/monitor.lock")
        self._lock_fd = fd
        (self.data_dir / PID_NAME).write_text(json.dumps({"pid": os.getpid(), "started_at": _iso(self.clock())}))

    def release(self):
        if self._lock_fd is not None:
            try:
                (self.data_dir / PID_NAME).unlink()
            except FileNotFoundError:
                pass
            os.close(self._lock_fd)  # closing the descriptor releases the flock
            self._lock_fd = None

    def install_signal_handlers(self):
        def handler(signum, _frame):
            if self.stop_requested:
                raise KeyboardInterrupt  # second signal: hard stop
            self.stop_requested = True
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, handler)

    # ---------------------------------------------------------------- the loop -----------------------------------------
    def _record_unavailable(self, reason):
        """D-111: the safe stop after repeated HTTP 5xx: a WARNING alert row and message, never BLOCKED.flag."""
        try:
            with self.conn:
                self.conn.execute("INSERT INTO alerts (alert_type, severity, message, created_at) VALUES ('script_stopped', 'normal', ?, datetime('now'))", (reason,))
        except sqlite3.Error:
            pass
        try:
            self.notify(discord_notify.format_alert("WARNING", "site unavailable", reason=reason))
        except Exception:  # noqa: BLE001
            pass

    def _alert(self, reason):
        try:
            self.notify(discord_notify.format_alert("CRITICAL", "monitor stopped", reason=reason))
        except Exception:  # noqa: BLE001 - an alert failure must not hide the stop
            pass

    def _wait_until(self, due, max_wait):
        """Sleep until `due` (wall clock) in short steps, noticing flags and stop requests within STEP_SECONDS. If the wall clock
        was set back so that `due` is further away than any wait we ever schedule (max_wait), the due time is pulled in."""
        while True:
            self.guard()
            self.heartbeat()
            remaining = due - self.clock()
            if remaining > max_wait + 60:
                due = self.clock() + max_wait
                self._set("monitor_next_cycle_at", f"{due:.0f}")
                remaining = max_wait
            if remaining <= 0:
                return due
            self.sleep(min(STEP_SECONDS, remaining))

    def run(self, max_cycles=None):
        """Run until stopped. Returns the stop reason: 'stop requested' | 'max cycles' | 'stopped: <why>'."""
        self.acquire()
        stale = mark_stale_runs(self.conn)          # D-080: runs left `running` by a dead monitor (the lock proves none is alive)
        if stale:
            log.warning("%d stale live scrape run(s) marked failed", stale)
        reason, cycles_done, failures = "stop requested", 0, int(_num(self._get("monitor_failures", 0)) or 0)
        http5xx, self._last_exc = 0, None
        try:
            self._set("monitor_running", "1")
            self._set("monitor_started_at", _iso(self.clock()))
            log.info("monitor started (interval %s s)", self.interval)
            self._set("monitor_stop_reason", "")
            now = self.clock()
            persisted = _num(self._get("monitor_next_cycle_at"))
            due = sanitize_next(persisted, now, self.rng, self.interval, self.jitter, self.first_delay_max)
            self._set("monitor_next_cycle_at", f"{due:.0f}")
            max_wait = max(self.interval * (1 + self.jitter), 60 * max(self.backoff), self._budget_wait, 3600) * 1.5 + (self.first_delay_max or config.MONITOR_RESTART_DELAY_MAX)
            while True:
                due = self._wait_until(due, max_wait)
                if max_cycles is not None and cycles_done >= max_cycles:
                    reason = "max cycles"
                    break
                outcome = self._one_cycle()
                cycles_done += 1
                if outcome != "failed":
                    http5xx = 0
                if outcome == "ok":
                    failures = 0
                    wait = next_delay(self.rng, self.interval, self.jitter)
                elif outcome == "expired":      # D-086: the login session expired inside the cycle: the cycle ended cleanly, the alert is recorded; the next cycle decides (renewal or end)
                    wait = next_delay(self.rng, self.interval, self.jitter)
                elif outcome == "failed":
                    failures += 1
                    exc = self._last_exc
                    status = getattr(exc, "status", None)
                    retry_after = min(float(getattr(exc, "retry_after_s", None) or 0.0), float(config.RETRY_AFTER_MAX_S))      # capped here too
                    http5xx = http5xx + 1 if (type(exc).__name__ == "HttpStatusError" and isinstance(status, int) and status >= 500) else 0
                    if http5xx >= config.SITE_5XX_STOP_AFTER:          # D-111: a SAFE stop (not a block): the site answered HTTP 5xx in this many consecutive failed cycles
                        reason = f"stopped: site unavailable (HTTP {status} in {http5xx} consecutive failed cycles; not a block, BLOCKED.flag was not written)"
                        self._record_unavailable(reason)
                        break
                    if failures >= self.failure_limit:
                        reason = f"stopped: {failures} failed cycles in a row"
                        self._alert(reason)
                        break
                    wait = max(next_delay(self.rng, self.interval, self.jitter),
                               60 * self.backoff[min(failures - 1, len(self.backoff) - 1)], retry_after)       # D-111: never earlier than the site's Retry-After (capped)
                    max_wait = max(max_wait, wait * 1.5 + 60)
                else:  # budget: wait for the budget window, never an error
                    wait = max(next_delay(self.rng, self.interval, self.jitter), self._budget_wait)
                    max_wait = max(max_wait, wait * 1.5 + 60)
                self._set("monitor_failures", failures)
                due = self.clock() + wait
                self._set("monitor_next_cycle_at", f"{due:.0f}")
        except MonitorDone as exc:
            reason = f"finished: {exc}"  # a clean end on purpose (pilot complete): no alert
        except MonitorStop as exc:
            reason = f"stopped: {exc}"
            if "stop requested" not in str(exc) and not isinstance(exc, SessionTimeUp):
                self._alert(str(exc))
        except KillFlagError as exc:  # a kill flag appeared inside a request: same as a flag found by the guard
            reason = f"stopped: {exc}"
            self._alert(str(exc))
        except SiteMaintenance as exc:   # D-113: the site's own closed-board page: a SAFE stop at the first detection (no BLOCKED.flag, the evidence JSON was written by the monitor)
            reason = "stopped: site under maintenance (the site's own closed-board page; not a block, BLOCKED.flag was not written): " + str(exc)[:120]
            self._record_unavailable(reason)
        except BlockedError as exc:  # the block detector already raised the red alert, wrote BLOCKED.flag and told Discord
            reason = f"stopped: block detected ({exc})"
        except RealSiteRefused as exc:
            reason = f"stopped: site guard refused ({type(exc).__name__})"
            self._alert(reason)
        except KeyboardInterrupt:
            reason = "stopped: hard stop"
        finally:
            log.info("monitor ended: %s", reason)
            for key, value in (("monitor_running", "0"), ("monitor_stop_reason", reason)):
                try:
                    self._set(key, value)
                except Exception:  # noqa: BLE001 - best effort: release() below MUST always run
                    pass
            self.release()
        return reason

    _budget_wait = 0

    def _one_cycle(self):
        """Returns 'ok' | 'failed' | 'budget'. Blocks / stop flags propagate (they end the monitor)."""
        self.guard()
        started = self.clock()
        try:
            result = self.cycle_fn(self.guard)
        except MonitorDone as exc:      # D-094 (E): a cycle that ends the monitor on purpose (the leak cap of a session / the pilot) is still a cycle: the Monitor page must show it
            self._set("monitor_last_cycle_at", _iso(started))
            self._set("monitor_cycles", int(self._get("monitor_cycles", 0) or 0) + 1)
            self._set("monitor_last_result", json.dumps({"finished": str(exc)[:200]}))
            raise
        except (BlockedError, SiteMaintenance, RealSiteRefused, MonitorStop):
            raise
        except SessionExpired as exc:
            message = f"session expired in the middle of a cycle ({exc}); the cycle ended cleanly, no block"
            log.warning(message)
            self._set("monitor_last_error", "session_expired")
            self._set("monitor_last_cycle_at", _iso(started))
            try:
                with self.conn:
                    self.conn.execute("INSERT INTO alerts (alert_type, severity, message, created_at) VALUES ('session_expired', 'critical', ?, datetime('now'))", (message,))
            except sqlite3.Error:
                pass
            try:
                self.notify(discord_notify.format_alert("CRITICAL", "session expired", reason=message))
            except Exception:  # noqa: BLE001 - an alert failure never hides the event
                pass
            return "expired"
        except PilotCapReached as exc:
            self._set("monitor_last_cycle_at", _iso(started))
            raise MonitorDone(str(exc)) from None
        except BudgetExhausted as exc:
            self._budget_wait = exc.retry_after
            log.info("cycle waits for the read budget: %s", exc.which)
            self._set("monitor_last_error", f"budget: {exc.which}")
            self._set("monitor_last_cycle_at", _iso(started))
            return "budget"
        except Exception as exc:  # noqa: BLE001 - a transient problem (network, 5xx, proxy down): back off, count, maybe stop
            self._last_exc = exc                     # D-111: the run loop looks at it (HTTP 5xx streak, Retry-After)
            log.warning("cycle failed: %s: %s", type(exc).__name__, str(exc).replace("\n", " ")[:200])  # L4-12 (messages are ours; browser errors are sanitised)
            self._set("monitor_last_error", type(exc).__name__)
            self._set("monitor_last_cycle_at", _iso(started))
            return "failed"
        log.info("cycle ok: %s", json.dumps(result, default=str)[:300] if isinstance(result, dict) else str(result)[:300])
        self._set("monitor_last_error", "")
        self._set("monitor_last_cycle_at", _iso(started))
        self._set("monitor_cycles", int(self._get("monitor_cycles", 0) or 0) + 1)
        self._set("monitor_last_result", json.dumps(result if isinstance(result, dict) else {"result": str(result)[:200]}))
        return "ok"


def read_state(conn, data_dir, now=time.time):
    """Everything the dashboard shows about the monitor (read only)."""
    get = lambda k, d=None: checkpoints.get(conn, k, d)  # noqa: E731
    heartbeat = _num(get("monitor_heartbeat"))
    age = max(0.0, now() - heartbeat) if heartbeat is not None else None
    next_at = _num(get("monitor_next_cycle_at"))
    try:
        next_text = _iso(next_at) if next_at is not None else None
    except (OverflowError, OSError, ValueError):
        next_text = None
    held = lock_held(data_dir)
    return {"running": held, "heartbeat_age": age, "stale": bool(held and age is not None and age > 3 * STEP_SECONDS + 60),
            "started_at": get("monitor_started_at"), "last_cycle_at": get("monitor_last_cycle_at"),
            "next_cycle_at": next_text,
            "last_error": get("monitor_last_error"), "last_result": get("monitor_last_result"), "cycles": get("monitor_cycles", "0"),
            "failures": get("monitor_failures", "0"), "stop_reason": get("monitor_stop_reason"), "flag": scan_flags(data_dir)}
