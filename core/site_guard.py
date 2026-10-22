"""Real-site guard: every request (navigation, redirect hop, POST, image) is checked here.

SITE_BASE_URL is ALWAYS the local mock. A non-loopback host is refused unless
  (a) data/PILOT_GATE_OPEN.flag exists (written only by tools/open_pilot_gate.py) and
      data/PILOT_DONE.flag does not (the gate closes again after the pilot), or
  (b) the phase-6 sample-capture mode is on: host == SITE_REAL_BASE_URL host, GET only
      (plus the login POST when explicitly allowed).
The decision uses urlparse().hostname + ipaddress.is_loopback, never string prefixes.
"""
import ipaddress
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlparse

from core import config

GATE_FLAG = "PILOT_GATE_OPEN.flag"
DONE_FLAG = "PILOT_DONE.flag"
REAL_URL_ENV = config.SITE_REAL_BASE_URL_ENV  # SITE_REAL_BASE_URL


class RealSiteRefused(RuntimeError):
    """A request to a non-loopback host was refused by the guard."""


def is_loopback_host(host):
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def protected_ports():
    """Local ports that are never a request target: the owner's proxies (8080 NVIDIA, 8081 dead vision proxy, 8082 third-party vision aggregator)
    and this project's dashboard."""
    return {8080, 8081, 8082, config.DASHBOARD_PORT}


def real_host():
    """Hostname of SITE_REAL_BASE_URL (the only host the sample-capture mode may touch), or None."""
    from dotenv import load_dotenv
    load_dotenv(config.ROOT / ".env")
    return urlparse(os.environ.get(REAL_URL_ENV, "")).hostname


# --- signed flags (L6-06): the gate and the reply switch are NOT "a file exists". A flag is a regular file, owned by us, whose JSON content
# carries an HMAC (key: data/.gate_key, created 0600 by the first write) over {name, data_dir, nonce, opened_at, info}. Only
# tools/open_pilot_gate.py (and tests) write them; a hand-made `touch` of the file opens nothing.
import calendar
import hashlib
import hmac
import json
import secrets
import time

REPLY_ON_FLAG = "REPLY_ON.flag"
KEY_NAME = ".gate_key"


def _base(data_dir):
    return Path(data_dir) if data_dir is not None else config.DATA_DIR


def _key(base, create=False):
    path = base / KEY_NAME
    if not path.is_file() and create:
        base.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None  # the key must be a regular file of ours, mode 600
        key = path.read_bytes()
        return key if len(key) == 32 else None  # an empty / short key signs nothing
    except OSError:
        return None


def _mac(key, name, base, nonce, opened_at, info):
    body = json.dumps({"name": name, "data_dir": str(base.resolve()), "nonce": nonce, "opened_at": opened_at, "info": info}, sort_keys=True)
    return hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()


def write_signed_flag(data_dir, name, info=None):
    """Write data/<name> atomically (mode 600) with an HMAC. Returns the path."""
    base = _base(data_dir)
    key = _key(base, create=True)
    nonce, opened_at, info = secrets.token_hex(8), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), info or {}
    payload = {"name": name, "nonce": nonce, "opened_at": opened_at, "info": info, "mac": _mac(key, name, base, nonce, opened_at, info)}
    tmp = base / f".{name}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload))
    os.replace(tmp, base / name)
    return base / name


def signed_flag_valid(data_dir, name):
    """True only for a regular (non-symlink) file owned by this user with a correct HMAC for THIS data dir."""
    base = _base(data_dir)
    path = base / name
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
            return False
        key = _key(base)
        if key is None:
            return False
        payload = json.loads(path.read_text(encoding="utf-8"))
        expected = _mac(key, payload["name"], base, payload["nonce"], payload["opened_at"], payload["info"])
        return payload["name"] == name and hmac.compare_digest(expected, str(payload["mac"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def flag_age_seconds(data_dir, name, now=None):
    """Age of a signed flag from its (signed) opened_at; None if it is missing / unreadable / not signed correctly."""
    base = _base(data_dir)
    if not signed_flag_valid(base, name):
        return None
    try:
        opened = calendar.timegm(time.strptime(json.loads((base / name).read_text(encoding="utf-8"))["opened_at"], "%Y-%m-%dT%H:%M:%SZ"))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (time.time() if now is None else now) - opened


def _fresh(data_dir, name):
    age = flag_age_seconds(data_dir, name)
    return age is not None and -300 <= age <= config.PILOT_GATE_TTL_S       # older than the TTL (6 h, D-061) or dated in the future = not open


def gate_open(data_dir=None):
    base = _base(data_dir)
    return _fresh(base, GATE_FLAG) and not (base / DONE_FLAG).exists()


def reply_switch_on(data_dir=None):
    """The runtime reply switch: a signed REPLY_ON.flag (written by open_pilot_gate.py only). OFF otherwise. Expires with the gate (6 h)."""
    return _fresh(_base(data_dir), REPLY_ON_FLAG)


def close_gate(data_dir=None, reason="pilot complete"):
    """The pilot is over (N13.1): write PILOT_DONE.flag, delete the gate flag and the reply switch. Idempotent. Only the OWNER deletes
    PILOT_DONE.flag (until then fetch_page refuses every non-loopback host)."""
    base = _base(data_dir)
    base.mkdir(parents=True, exist_ok=True)
    done = base / DONE_FLAG
    first_error = None
    for name in (GATE_FLAG, REPLY_ON_FLAG):       # the flags that OPEN things go first, each step on its own: one failure never leaves the other open (audit Phase III M2)
        try:
            (base / name).unlink(missing_ok=True)
        except OSError as exc:
            first_error = first_error or exc
    try:
        if not done.exists():
            done.write_text(json.dumps({"closed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "reason": reason[:200]}), encoding="utf-8")
            os.chmod(done, 0o600)
    except OSError as exc:
        first_error = first_error or exc
    if first_error is not None:
        raise first_error
    return done


def close_gate_if_open(data_dir=None, reason="pilot complete"):
    """Close only a gate that is really open: a pilot rehearsal against the mock must never write PILOT_DONE.flag into the real data dir."""
    if gate_open(data_dir):
        return close_gate(data_dir, reason)
    return None


def check_url_allowed(url, method="GET", *, data_dir=None, sample_mode=False, allow_login_post=False):
    """Raise RealSiteRefused unless the request may go out. Loopback is always allowed."""
    url = url or ""
    # Python's urlparse and Chromium/Playwright (WHATWG) disagree on backslashes, whitespace, control
    # characters and userinfo; any such URL is refused outright so the guard and the network stack
    # can never see different hosts.
    if re.search(r"[\\\s\x00-\x1f\x7f]", url):
        raise RealSiteRefused("URL contains backslash, whitespace or control characters")
    parsed = urlparse(url)
    if "@" in parsed.netloc:
        raise RealSiteRefused("URL contains userinfo ('@' in the authority)")
    if parsed.scheme not in ("http", "https"):
        if parsed.scheme in ("about", "data", "blob") and not parsed.netloc:
            return  # inert, no network
        raise RealSiteRefused(f"scheme {parsed.scheme!r} is not allowed")
    host = parsed.hostname
    if is_loopback_host(host):
        try:
            port = parsed.port
        except ValueError:
            raise RealSiteRefused("URL has an invalid port") from None
        if port in protected_ports():  # L6-03: a hostile link / redirect must never reach the owner's proxies or the dashboard
            raise RealSiteRefused(f"loopback port {port} is protected (proxy / dashboard): never a request target")
        return
    if gate_open(data_dir):
        # L6-02: an open gate allows the FORUM host only (exactly SITE_REAL_BASE_URL's hostname), never "every host":
        # a redirect, a tracker, a scraped link or a wrong --base-url pointing elsewhere stays refused.
        if host and host == real_host():
            return
        raise RealSiteRefused(f"host {host!r} is not the configured forum host: refused even with the gate open")
    if sample_mode and host and host == real_host():
        method = method.upper()
        if method == "GET" or (method == "POST" and allow_login_post):
            return
        raise RealSiteRefused(f"sample-capture mode allows GET (and the login POST) only, got {method}")
    raise RealSiteRefused(f"non-loopback host {host!r} refused (no {GATE_FLAG}, no sample-capture mode)")


def note_real_request(url, data_dir=None):
    """Count a request that is about to go to a NON-loopback host (the owner can see the counter: it must be 0 before the pilot)."""
    from core import request_budget
    if not is_loopback_host(urlparse(url or "").hostname):
        request_budget.record_real(data_dir)
