"""Session expiry and renewal for a SUPERVISED session (D-086; owner decision "B + C proactive", docs/AUTO_RELOGIN_PROPOSAL.md).

B  `ExpiryProbe`: tells a login session that expired in the MIDDLE of a cycle from a block. It says "expired" only when ALL hold: a known login path whose form fields (username +
   password inputs) are on the page, status 200 (never 403/429/5xx), no CAPTCHA / challenge / block wording (the normal detector, run on the same page, finds nothing), the session
   check at the start of THIS cycle was valid, and it is the first expiry of this session. Anything else stays a block (BLOCKED.flag, full stop).
C  `renew_session`: PROACTIVE renewal at a cycle boundary - a fresh browser context logs in (ONE attempt, no retry) while the saved session stays untouched, the new state is verified with
   the normal session check, and only then swapped in atomically (the previous file kept as a 0600 backup). A failed verification keeps the old session. CAPTCHA / 2FA / unexpected page /
   rejected password / network error end the session (LoginNeedsManual -> SessionLost). Caps: `ReloginPolicy`.
Cookie metadata: only NAMES and EXPIRY TIMES are ever read from the saved state (a sidecar `<session>.meta.json`, 0600); cookie values are never read, printed or stored elsewhere."""
import json
import os
import re
import shutil
import time
from pathlib import Path

from core import block_detector, config, request_budget, site_guard

META_SUFFIX = ".meta.json"
_NOTICE = re.compile(r"class\s*=\s*[\"'][^\"']*\b(error|alert|notice|warning|banned|suspend\w*|blocked|captcha)\b", re.I)
_WORDS = re.compile(r"\b(banned|suspended|blocked|forbidden|invalid|incorrect|too many|locked|disabled|denied|captcha)\b", re.I)


# ------------------------------------------------------------------ cookie metadata (names + expiry times, never values)
def cookie_meta(state_path):
    """[{name, domain, expires (epoch seconds, or None for a session cookie)}] read from a Playwright storage-state file. Values are not even kept in memory."""
    try:
        data = json.loads(Path(state_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    cookies = data.get("cookies", []) if isinstance(data, dict) else []
    for c in cookies if isinstance(cookies, list) else []:
        if not isinstance(c, dict):                      # audit M4: an odd entry is skipped, never a crash
            continue
        exp = c.get("expires")
        out.append({"name": str(c.get("name", ""))[:60], "domain": str(c.get("domain", ""))[:80],
                    "expires": float(exp) if isinstance(exp, (int, float)) and exp > 0 else None})
    return out


def write_meta(state_path, now=None):
    """Sidecar written when a session is CREATED (login / manual login / capture): creation time + cookie names and expiry times."""
    meta = {"created_at": time.time() if now is None else now, "cookies": cookie_meta(state_path)}
    target = Path(str(state_path) + META_SUFFIX)
    target.write_text(json.dumps(meta), encoding="utf-8")
    os.chmod(target, 0o600)
    return meta


def read_meta(state_path):
    """The sidecar, or a fallback for a session created before D-086: the state file's modification time (marked `from_mtime`)."""
    try:
        meta = json.loads(Path(str(state_path) + META_SUFFIX).read_text(encoding="utf-8"))
        if isinstance(meta, dict) and isinstance(meta.get("created_at"), (int, float)):
            return {**meta, "from_mtime": False}
    except (OSError, ValueError):
        pass
    try:
        return {"created_at": os.stat(state_path).st_mtime, "cookies": cookie_meta(state_path), "from_mtime": True}
    except OSError:
        return None


def known_expiry(meta, names):
    """Earliest expiry (epoch s) among the PERSISTENT cookies named in `names`; None when none of them has one (a session cookie: the server decides, unknown)."""
    times = [c["expires"] for c in (meta or {}).get("cookies", []) if c.get("name") in set(names) and c.get("expires")]
    return min(times) if times else None


def renewal_due(state_path, names, now=None, age_threshold=None, lead=None):
    """(due?, reason): the expiry is KNOWN and close, or the measured session age passed the configured threshold. Never a guess about the server."""
    now = time.time() if now is None else now
    age_threshold = config.RELOGIN_AGE_THRESHOLD_S if age_threshold is None else age_threshold
    lead = config.RELOGIN_LEAD_S if lead is None else lead
    meta = read_meta(state_path)
    if meta is None:
        return False, "no session file"
    exp = known_expiry(meta, names)
    if exp is not None and exp - now <= lead:
        return True, f"known cookie expiry in {max(0, exp - now) / 3600:.1f} h"
    age = now - meta["created_at"]
    if age >= age_threshold:
        return True, f"session age {age / 86400:.1f} days >= threshold {age_threshold / 86400:.1f} days" + (" (age from the file time)" if meta.get("from_mtime") else "")
    return False, f"session age {age / 86400:.2f} days, known expiry " + ("none" if exp is None else f"in {(exp - now) / 86400:.1f} days")


# ------------------------------------------------------------------ the caps
class ReloginPolicy:
    """What the owner allowed for THIS session (--allow-relogin N, default 0) and the hard caps. A renewal is COUNTED before it starts (fail closed)."""

    def __init__(self, data_dir, session_id, allow=0, session_reads_cap=None):
        self.data_dir, self.session_id = data_dir, session_id
        self.allow = max(0, min(int(allow or 0), config.RELOGIN_MAX_PER_SESSION))
        self.reads_cap = session_reads_cap
        self.kind = f"relogin:{session_id}"

    def used(self):
        return request_budget.total_used(self.data_dir, self.kind)

    def check(self):
        """(ok, reason)."""
        from adapters.darkforums import auth
        if self.allow <= 0:
            return False, "--allow-relogin is 0 (the owner did not allow any re-login for this session)"
        if self.used() >= self.allow:
            return False, f"the session already used its {self.allow} renewal(s)"
        if auth.login_failures(self.data_dir) >= auth.MAX_LOGIN_ATTEMPTS:
            return False, f"the global login-failure cap ({auth.MAX_LOGIN_ATTEMPTS}) is reached"
        hour, day = request_budget.usage(self.data_dir, "relogin")
        if hour >= 1 or day >= config.RELOGIN_MAX_PER_DAY:
            return False, f"rolling cap reached (1 per hour, {config.RELOGIN_MAX_PER_DAY} per 24 h)"
        if self.reads_cap is not None:
            left = self.reads_cap - request_budget.total_used(self.data_dir, f"session:{self.session_id}")
            if left < config.RELOGIN_MIN_READS_LEFT:
                return False, f"only {left} document reads left in the session (a renewal needs {config.RELOGIN_MIN_READS_LEFT})"
        return True, "allowed"

    def consume(self):
        """Count the renewal in both counters BEFORE any request is made. Raises request_budget errors when a cap is hit."""
        request_budget.charge(self.data_dir, "relogin", hour_cap=1, day_cap=config.RELOGIN_MAX_PER_DAY)
        request_budget.charge_total(self.data_dir, self.kind, max(1, self.allow))


# ------------------------------------------------------------------ B: expiry versus block
class ExpiryProbe:
    """Callable(obs) -> bool for BlockMonitor. See the module docstring for the conditions. `mark_cycle_valid()` is called by the supervised session check of each cycle."""

    def __init__(self, sel, data_dir, session_id):
        self.sel, self.data_dir, self.session_id = sel, data_dir, session_id
        self.cycle_valid = False

    def mark_cycle_valid(self, valid=True):
        self.cycle_valid = bool(valid)

    @property
    def _kind(self):
        return f"session_expired:{self.session_id}"

    def __call__(self, obs):
        try:
            return self._strict(obs)
        except Exception:  # noqa: BLE001 - doubt is a block
            return False

    def _strict(self, obs):
        if not self.cycle_valid or obs.get("status") != 200:
            return False
        if request_budget.total_used(self.data_dir, self._kind) > 0:        # second expiry in the same session: a block
            return False
        final_url, html = obs.get("final_url") or "", obs.get("html") or ""
        if not block_detector._is_login(final_url) or block_detector._is_login(obs.get("url")):
            return False
        low = html.lower()
        user, cred = str(self.sel.get("username_field", "username")).lower(), str(self.sel.get("password_field", "password")).lower()
        if not (f'name="{user}"' in low or f"name='{user}'" in low or f"name={user}" in low) or not (f'name="{cred}"' in low or f"name='{cred}'" in low or f"name={cred}" in low):
            return False                                                       # not the known login form: unknown page
        if _NOTICE.search(low) or _WORDS.search(low):                           # an error / notice / ban banner on the login page (audit M4): not a plain expiry
            return False
        verdict = block_detector.BlockDetector(status_streak_limit=0).observe({**obs, "logged_in": False, "html": html})
        if verdict["blocked"]:                                                  # CAPTCHA / challenge / block wording on that page: a block
            return False
        request_budget.bump_total(self.data_dir, self._kind)                    # consumed: the next one in this session is a block
        self.cycle_valid = False
        return True


# ------------------------------------------------------------------ C: renewal
def _backup(path):
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = Path(f"{path}.bak-{stamp}")
    fd = os.open(backup, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out, open(path, "rb") as src:
        shutil.copyfileobj(src, out)
    return backup


def renew_session(path, *, kind, policy, base_url, data_dir, monitor, sel, db_path=None, notify=None, headless=True):
    """One renewal attempt. Returns "renewed" | "verification_failed". Raises LoginNeedsManual (CAPTCHA / 2FA / unexpected page / rejected password / network error / cap)
    and BlockedError / RealSiteRefused / budget errors - the callers turn those into the end of the session. The saved session is replaced ONLY by a verified new one."""
    from adapters.darkforums import auth
    ok, why = policy.check()
    if not ok:
        raise auth.LoginNeedsManual(f"renewal not allowed: {why}")
    policy.consume()                                                            # counted BEFORE anything leaves
    site_guard.ledger_append(data_dir, {"event": "relogin", "kind": kind, "session": policy.session_id, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                        "phase": os.environ.get("DARKWATCH_LEDGER_PHASE", "live")}) if _real_ledger(data_dir) else None
    tmp = str(path) + ".new"
    Path(tmp).unlink(missing_ok=True)
    try:
        auth.login(tmp, base_url=base_url, data_dir=data_dir, monitor=monitor, sel=sel, headless=headless, db_path=db_path, notify=notify, fresh=True, max_attempts=1)
        status = auth.check_session(tmp, base_url=base_url, data_dir=data_dir, monitor=monitor, sel=sel, headless=headless)
        if not status.valid:
            auth._alert(db_path, "script_stopped", "session renewal: the new session did not verify; the old session is kept, no retry", notify, discord=True)
            return "verification_failed"
        backup = _backup(path) if Path(path).is_file() else None
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)                                                   # atomic: readers see the old file or the new one, never half of one
        if Path(tmp + META_SUFFIX).is_file():
            os.replace(tmp + META_SUFFIX, str(path) + META_SUFFIX)
        else:
            write_meta(path)
        return "renewed" if backup is None else "renewed"
    finally:
        Path(tmp).unlink(missing_ok=True)
        Path(tmp + META_SUFFIX).unlink(missing_ok=True)


def _real_ledger(data_dir):
    return site_guard.ledger_path(data_dir).is_file()


def ensure_session_supervised(path, *, policy, probe, base_url, data_dir, monitor, sel, db_path=None, notify=None, headless=True):
    """The session check of a supervised cycle (replaces auth.ensure_session there). Valid -> (maybe) proactive renewal at this boundary. Invalid -> a renewal only if the owner allowed
    it, else the session ends. Returns a short status string; raises SessionLost to end the session."""
    from adapters.darkforums import auth
    from core.live_monitor import SessionLost
    status = auth.check_session(path, base_url=base_url, data_dir=data_dir, monitor=monitor, sel=sel, headless=headless)
    if status.valid:
        probe.mark_cycle_valid(True)
        due, why = renewal_due(path, sel.get("login_cookie_names", []))
        if due and policy.check()[0]:
            try:
                result = renew_session(path, kind="proactive", policy=policy, base_url=base_url, data_dir=data_dir, monitor=monitor, sel=sel, db_path=db_path, notify=notify, headless=headless)
            except (auth.LoginNeedsManual) as exc:
                raise SessionLost(f"session renewal failed ({exc}); no second attempt") from None
            probe.mark_cycle_valid(True)
            return f"{result} ({why})"
        return "valid" + (f" (renewal due: {why}; not allowed: {policy.check()[1]})" if due else "")
    probe.mark_cycle_valid(False)
    auth._alert(db_path, "session_expired", f"session not valid at the start of a cycle: {status.message}", notify, discord=True)
    ok, why = policy.check()
    if not ok:
        raise SessionLost(f"the session expired and may not be renewed ({why})")
    try:
        result = renew_session(path, kind="reactive", policy=policy, base_url=base_url, data_dir=data_dir, monitor=monitor, sel=sel, db_path=db_path, notify=notify, headless=headless)
    except auth.LoginNeedsManual as exc:
        raise SessionLost(f"re-login failed ({exc}); no second attempt") from None
    if result != "renewed":
        raise SessionLost("re-login did not verify; no second attempt")
    probe.mark_cycle_valid(True)
    return "renewed (reactive)"
