"""Session handling for the target forum: health check and capped automatic re-login.

Credentials come ONLY from the environment (.env via python-dotenv) and are never printed or
logged. Auto re-login is capped (MAX_LOGIN_ATTEMPTS = 3, owner decision 9/14). A real CAPTCHA goes
through the block detector (full stop + BLOCKED.flag + alerts). 2FA or any unexpected page stops
the auto login, raises an alert and falls back to scripts/login_manual.py. Wrong credentials stop
at once (never retried: repeated bad passwords could lock the account).
"""
import os
import time
from dataclasses import dataclass

from dotenv import load_dotenv

from adapters.darkforums import selectors
from core import block_detector, config, discord_notify, fetch
from core import request_budget
from core.request_budget import BudgetExhausted
from core.site_guard import RealSiteRefused

MAX_LOGIN_ATTEMPTS = 3
LOGIN_FAIL_KEY = "login_fail"  # persisted in request_budget.db: failed automatic logins since the last success (cap holds across runs, P5-C)


def login_failures(data_dir=None):
    try:
        return request_budget.total_used(data_dir, LOGIN_FAIL_KEY)
    except Exception:  # noqa: BLE001 - an unreadable counter file means "cap reached": fail toward caution (never more login attempts)
        return MAX_LOGIN_ATTEMPTS


def reset_login_cap(data_dir=None):
    """After a successful login (automatic or by hand with scripts/login_manual.py) the counter starts again."""
    request_budget.reset_total(data_dir, LOGIN_FAIL_KEY)


def _note_login_failure(data_dir):
    try:
        request_budget.bump_total(data_dir, LOGIN_FAIL_KEY)
    except Exception:  # noqa: BLE001 - a broken counter file must not hide the real problem
        pass
USER_ENV = "SITE_USERNAME"
CRED_ENV = "SITE_PASSWORD"
SESSION_PATH_ENV = "SESSION_STORAGE_PATH"
RETRY_BACKOFF_S = (2, 5)


class LoginNeedsManual(RuntimeError):
    """Automatic login cannot continue (2FA, unexpected page, bad credentials, cap reached): use login_manual.py."""


@dataclass
class SessionStatus:
    valid: bool
    message: str


def session_path():
    load_dotenv(config.ROOT / ".env")
    raw = os.environ.get(SESSION_PATH_ENV) or "./data/darkforums_session.json"
    path = os.path.expanduser(raw)
    return path if os.path.isabs(path) else str(config.ROOT / path)


def _url(base_url, path):
    return base_url.rstrip("/") + path


def check_session(path=None, *, base_url=None, data_dir=None, monitor=None, sel=None, headless=True):
    """Health check: load the saved session, open a page that needs login. Never raises for a bad session."""
    path = path or session_path()
    base_url = base_url or config.SITE_BASE_URL
    sel = sel or selectors.load()
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return SessionStatus(False, "no session file (log in first)")
    try:
        import json
        json.loads(open(path, encoding="utf-8").read())
    except ValueError:
        return SessionStatus(False, "session file is corrupt (not valid JSON)")
    result = fetch.fetch_page(_url(base_url, sel["protected_path"]), session_path=path, headless=headless,
                              logged_in=False, data_dir=data_dir, monitor=monitor)
    if result.status >= 400 or result.status == 0:      # D-111: a themed 503 page can carry the logged-in marker; an error answer is NOT "session valid" and not "expired" either (no re-login): the read failed
        fetch.require_ok(result)
    if sel["logged_in_marker"] in result.html:
        return SessionStatus(True, "session valid")
    return SessionStatus(False, "session expired or invalid (login page / no logged-in marker)")


def _credentials():
    load_dotenv(config.ROOT / ".env")
    user, cred = os.environ.get(USER_ENV, ""), os.environ.get(CRED_ENV, "")
    if not user or not cred:
        raise LoginNeedsManual(f"{USER_ENV}/{CRED_ENV} are not set in the environment (.env)")
    return user, cred


def _alert(db_path, alert_type, message, notify, discord=True):
    """Record the alert in the DB (if given) and send Discord (operational emergencies only). Never raises."""
    if db_path is not None:
        try:
            from core import db
            conn = db.connect(db_path)
            with conn:
                conn.execute("INSERT INTO alerts (alert_type, severity, message, created_at) VALUES (?, 'critical', ?, datetime('now'))",
                             (alert_type, message))
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    if not discord:
        return
    try:
        (notify or discord_notify.send_alert)(discord_notify.format_alert("CRITICAL", message))
    except Exception:  # noqa: BLE001
        pass


def login(path=None, *, base_url=None, data_dir=None, monitor=None, sel=None, headless=True,
          db_path=None, notify=None, sleep=time.sleep, fresh=False, max_attempts=MAX_LOGIN_ATTEMPTS):
    """Automatic login from the environment, at most MAX_LOGIN_ATTEMPTS attempts, then save the session.

    Returns True on success. Raises BlockedError on a CAPTCHA/block (flag + alerts already done) and
    LoginNeedsManual on 2FA, an unexpected page, wrong credentials or when the cap is reached.
    """
    path = path or session_path()
    base_url = base_url or config.SITE_BASE_URL
    sel = sel or selectors.load()
    user, cred = _credentials()
    last_problem = "no attempt made"
    # D-086: `fresh` = a brand-new browser context (the saved session is neither loaded nor touched); `max_attempts=1` = no retry at all (renewal)
    for attempt in range(1, min(max_attempts, MAX_LOGIN_ATTEMPTS) + 1):
        if login_failures(data_dir) >= MAX_LOGIN_ATTEMPTS:  # P5-C: the cap is global (across processes and restarts), not per call
            _alert(db_path, "script_stopped", f"automatic login refused: {MAX_LOGIN_ATTEMPTS} failed attempts since the last success; use login_manual.py", notify, discord=False)
            raise LoginNeedsManual(f"login cap reached ({MAX_LOGIN_ATTEMPTS} failed attempts since the last success): no request made")
        try:
            with fetch.BrowserSession(path if os.path.isfile(path) and not fresh else None, headless=headless) as session:
                fetch.fetch_page(_url(base_url, sel["login_path"]), session=session, data_dir=data_dir, monitor=monitor)
                result = fetch.fetch_page(
                    _url(base_url, sel["login_post_path"]), method="POST", session=session, data_dir=data_dir,
                    monitor=monitor, allow_login_post=True, data={"action": "do_login", sel["username_field"]: user,
                                           sel["password_field"]: cred, sel["remember_field"]: "yes"})
                html = result.html
                if any(t.lower() in html.lower() for t in sel["invalid_login_text"]):
                    _alert(db_path, "script_stopped", "login failed: credentials rejected, auto login stopped (no retry); use login_manual.py", notify)
                    raise LoginNeedsManual("credentials rejected by the site (not retried)")
                if any(t.lower() in html.lower() for t in sel["twofactor_text"]):
                    _alert(db_path, "script_stopped", "login needs 2FA, auto login stopped; use login_manual.py", notify)
                    raise LoginNeedsManual("two-factor authentication requested")
                if sel["logged_in_marker"] not in html:
                    last_problem = "unexpected page after login"
                    _alert(db_path, "script_stopped", "login returned an unexpected page, auto login stopped; use login_manual.py", notify)
                    raise LoginNeedsManual(last_problem)
                session.save_state(path)
                reset_login_cap(data_dir)
                return True
        except (block_detector.BlockedError, block_detector.SiteMaintenance, RealSiteRefused, BudgetExhausted):  # D-113 audit M2: maintenance is not a failed login attempt
            raise
        except LoginNeedsManual:
            _note_login_failure(data_dir)  # credentials rejected / 2FA / unexpected page: one failed attempt
            raise
        except Exception as exc:  # noqa: BLE001 - transient (network, timeout, 5xx): retry within the cap
            _note_login_failure(data_dir)
            last_problem = type(exc).__name__
            if attempt < min(max_attempts, MAX_LOGIN_ATTEMPTS):
                sleep(RETRY_BACKOFF_S[0] * attempt)
    tried = min(max_attempts, MAX_LOGIN_ATTEMPTS)
    _alert(db_path, "script_stopped", f"auto login failed {tried} time(s) ({last_problem}); use login_manual.py", notify)
    raise LoginNeedsManual(f"login failed after {tried} attempts ({last_problem})")


def ensure_session(path=None, **kwargs):
    """Return a valid session: health check first, automatic capped re-login if it expired."""
    status = check_session(path, **{k: v for k, v in kwargs.items() if k in ("base_url", "data_dir", "monitor", "sel", "headless")})
    if status.valid:
        return status
    _alert(kwargs.get("db_path"), "session_expired", f"session not valid: {status.message}", kwargs.get("notify"), discord=False)
    login(path, **kwargs)
    return SessionStatus(True, "re-logged in")
