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
SESSION_GATE_FLAG = "SESSION_GATE_OPEN.flag"   # D-083: a supervised session after the pilot; PILOT_DONE.flag stays where it is (only the owner removes it)
SESSION_DONE_FLAG = "SESSION_DONE.flag"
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


def _fresh(data_dir, name, ttl=None):
    age = flag_age_seconds(data_dir, name)
    return age is not None and -300 <= age <= (config.PILOT_GATE_TTL_S if ttl is None else ttl)       # older than the TTL (6 h, D-061) or dated in the future = not open


def gate_open(data_dir=None):
    base = _base(data_dir)
    if _fresh(base, GATE_FLAG) and not (base / DONE_FLAG).exists():
        return True
    return session_gate_open(base)


def session_info(data_dir=None):
    """The signed info of an open SESSION gate (its session_id, ...) or None. Same rules as the pilot gate: signed, owned by us, not older than 6 h."""
    base = _base(data_dir)
    if not _fresh(base, SESSION_GATE_FLAG):
        return None
    try:
        info = json.loads((base / SESSION_GATE_FLAG).read_text(encoding="utf-8")).get("info") or {}
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) and str(info.get("session_id") or "") else None


def session_closed(data_dir, session_id):
    """True when SESSION_DONE.flag says THIS session ended (a later session has another id and is not closed by it)."""
    try:
        done = json.loads((_base(data_dir) / SESSION_DONE_FLAG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(done, dict) and done.get("session_id") == session_id


_ACTIVE_SESSION = None   # D-086: the session this PROCESS is running (set only by tools/run_monitor.py --session); other processes never get the session gate's permission


def activate_session(session_id):
    """Declare that THIS process is the supervised session `session_id` (run_monitor --session does it after checking the signed flag). Without it the open session flag
    permits nothing in this process: run_monitor without --session, backfill, image fetch, capture tools or any direct fetch_page cannot ride on the session gate."""
    global _ACTIVE_SESSION
    _ACTIVE_SESSION = str(session_id) if session_id else None


def active_session():
    return _ACTIVE_SESSION


def session_flag_open(data_dir=None):
    """The OWNER's permission exists (signed, fresh, not closed by SESSION_DONE.flag) - used by the runner, the preflight and the watchdog. It permits nothing by itself."""
    info = session_info(data_dir)
    return info is not None and not session_closed(data_dir, info["session_id"])


def session_gate_open(data_dir=None):
    """The permission exists AND this process is that session: the only case where the session gate lets a request to the real forum out."""
    info = session_info(data_dir)
    return info is not None and not session_closed(data_dir, info["session_id"]) and _ACTIVE_SESSION == info["session_id"]


def close_session(data_dir=None, reason="session complete", session_id=None, summary=None):
    """End a supervised session: the flags that OPEN things go first (session gate, reply switch), then SESSION_DONE.flag (session id, reason, numbers).
    Idempotent. Never touches PILOT_DONE.flag. Returns the path of SESSION_DONE.flag."""
    base = _base(data_dir)
    base.mkdir(parents=True, exist_ok=True)
    session_id = session_id or (session_info(base) or {}).get("session_id") or "unknown"
    first_error = None
    for name in (SESSION_GATE_FLAG, REPLY_ON_FLAG):
        try:
            (base / name).unlink(missing_ok=True)
        except OSError as exc:
            first_error = first_error or exc
    done = base / SESSION_DONE_FLAG
    try:
        done.write_text(json.dumps({"session_id": session_id, "closed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "reason": reason[:200], "summary": summary or {}}), encoding="utf-8")
        os.chmod(done, 0o600)
    except OSError as exc:
        first_error = first_error or exc
    if first_error is not None:
        raise first_error
    return done


# ---------------------------------------------------------------- D-114: the DEVELOPMENT WINDOW
# The owner opens it ONCE (tools/open_dev_window.py --open): a signed flag valid up to config.DEV_WINDOW_TTL_S (8 h). It lets the BUILDER read the real forum through our own fetcher
# (ledger, site lock, rate limiter, evidence capture, global read budget) for development and layout checks. It is NOT gate_open(): the pilot / session consumers (replies, vision,
# image fetch, Discord) never see it. GET / HEAD of the forum host only, from the process that activated it (tools/dev_probe.py). A hard stop closes it for the rest of the UTC day.
DEV_WINDOW_FLAG = "DEV_WINDOW_OPEN.flag"
DEV_DAY_STOP = "DEV_DAY_STOP.flag"
_ACTIVE_DEV_WINDOW = None


def dev_window_info(data_dir=None):
    """The signed info of an open development window (window_id, ...) or None: signed, owned by us, not older than 8 h."""
    base = _base(data_dir)
    if not _fresh(base, DEV_WINDOW_FLAG, config.DEV_WINDOW_TTL_S):
        return None
    try:
        info = json.loads((base / DEV_WINDOW_FLAG).read_text(encoding="utf-8")).get("info") or {}
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) and str(info.get("window_id") or "") else None


def activate_dev_window(window_id):
    """Declare that THIS process is the development probe of window `window_id` (tools/dev_probe.py after checking the signed flag). Other processes get nothing from the window."""
    global _ACTIVE_DEV_WINDOW
    _ACTIVE_DEV_WINDOW = str(window_id) if window_id else None


def active_dev_window():
    return _ACTIVE_DEV_WINDOW


_MEM_DAY_STOP = {}      # fallback when the stop file cannot be written: this process still refuses
DEV_STREAK_FILE = "DEV_5XX_STREAK.json"


def dev_day_stop(data_dir=None, today=None):
    """The reason of today's (UTC) hard stop, or None. FAIL CLOSED (audit M5): the record is signed; a file that exists but is unreadable or has a wrong MAC counts as a stop (only the owner
    deletes it); a stop written on an earlier day no longer counts."""
    day = today or time.strftime("%Y-%m-%d", time.gmtime())
    base = _base(data_dir)
    mem = _MEM_DAY_STOP.get(str(base.resolve()))
    if mem and mem[0] == day:
        return mem[1]
    path = base / DEV_DAY_STOP
    if not os.path.lexists(path):
        return None
    if not signed_flag_valid(base, DEV_DAY_STOP):
        return "stop record unreadable or not signed correctly (treated as stopped; the owner removes data/" + DEV_DAY_STOP + " after looking)"
    try:
        info = json.loads(path.read_text(encoding="utf-8")).get("info") or {}
    except (OSError, ValueError):
        return "stop record unreadable (treated as stopped)"
    return str(info.get("reason") or "stopped") if info.get("date") == day else None


def write_dev_day_stop(data_dir, reason):
    """A hard stop (block, maintenance, challenge, two consecutive 5xx): the window refuses every request until the next UTC day. A failed write still stops this process (memory)."""
    base = _base(data_dir)
    day = time.strftime("%Y-%m-%d", time.gmtime())
    _MEM_DAY_STOP[str(base.resolve())] = (day, str(reason)[:300])
    try:
        write_signed_flag(base, DEV_DAY_STOP, {"date": day, "reason": str(reason)[:300]})
    except OSError:
        pass


def dev_5xx_streak(data_dir=None):
    """Consecutive HTTP 5xx answers counted ACROSS probe runs (audit M5). An unreadable file counts as 1 (cautious)."""
    path = _base(data_dir) / DEV_STREAK_FILE
    if not os.path.lexists(path):
        return 0
    try:
        return max(0, int(json.loads(path.read_text(encoding="utf-8")).get("n")))
    except (OSError, ValueError, TypeError, AttributeError):
        return 1


def set_dev_5xx_streak(data_dir, n):
    path = _base(data_dir) / DEV_STREAK_FILE
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"n": int(n), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}))
    except OSError:
        pass


def dev_window_gate_open(data_dir=None):
    """The window exists (signed, fresh) AND this process is its probe AND no hard stop was written today. The only case where the development window lets a GET to the forum out."""
    info = dev_window_info(data_dir)
    return info is not None and _ACTIVE_DEV_WINDOW == info["window_id"] and dev_day_stop(data_dir) is None


def close_dev_window(data_dir=None):
    """Remove the window flag (idempotent). A running probe is refused at its next request."""
    try:
        (_base(data_dir) / DEV_WINDOW_FLAG).unlink(missing_ok=True)
    except OSError:
        return False
    return True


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


def check_url_allowed(url, method="GET", *, data_dir=None, sample_mode=False, allow_login_post=False, write_ok=False):
    """Raise RealSiteRefused unless the request may go out. Loopback is always allowed.
    A NON-GET method to the real forum needs `write_ok` (the reply layer) or `allow_login_post` (the login): the read-only layers (scraper, backfill, monitor, image fetch, page scripts
    seen by the route guard) can never send POST/PUT/PATCH/DELETE to the real site, even with the pilot gate open (D-068)."""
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
    from core import analysis_mode
    analysis_mode.refuse_site(f"a request to {host!r}")      # D-107: analysis-only mode (BLOCKED.flag ignored for local text analysis) never reaches a non-loopback host
    if gate_open(data_dir):
        # L6-02: an open gate allows the FORUM host only (exactly SITE_REAL_BASE_URL's hostname), never "every host":
        # a redirect, a tracker, a scraped link or a wrong --base-url pointing elsewhere stays refused.
        if host and host == real_host():
            if str(method).upper() not in ("GET", "HEAD") and not (write_ok or allow_login_post):
                raise RealSiteRefused(f"{str(method).upper()} to the real forum is allowed only from the login / reply layer: read-only modules cannot write")
            return
        raise RealSiteRefused(f"host {host!r} is not the configured forum host: refused even with the gate open")
    if sample_mode and host and host == real_host():
        method = method.upper()
        if method == "GET" or (method == "POST" and allow_login_post):
            return
        raise RealSiteRefused(f"sample-capture mode allows GET (and the login POST) only, got {method}")
    if dev_window_gate_open(data_dir):            # D-114: GET / HEAD of the forum host only, never a write, never another host
        if host and host == real_host() and str(method).upper() in ("GET", "HEAD"):
            return
        raise RealSiteRefused(f"the development window allows GET / HEAD of the forum host only, got {str(method).upper()} {host!r}")
    raise RealSiteRefused(f"non-loopback host {host!r} refused (no {GATE_FLAG}, no sample-capture mode)")


LEDGER_NAME = "real_site_requests.jsonl"


class LedgerError(RuntimeError):
    """The real-site request ledger is missing / unreadable / not writable."""


def ledger_path(data_dir=None):
    return _base(data_dir) / LEDGER_NAME


def ledger_append(data_dir, record):
    """Append ONE json line (flock + fsync). Raises LedgerError if it cannot be written (callers then refuse the request: fail closed)."""
    import fcntl
    path = ledger_path(data_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(json.dumps(record, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(path, 0o600)
    except OSError as exc:
        raise LedgerError(f"real-site ledger not writable: {type(exc).__name__}") from None


def ledger_read(data_dir=None):
    """All records of the ledger. Raises LedgerError when the file is missing or any line is unreadable."""
    path = ledger_path(data_dir)
    if not path.is_file():
        raise LedgerError(f"real-site ledger missing: {path.name}")
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as exc:
        raise LedgerError(f"real-site ledger unreadable: {type(exc).__name__}") from None


def ledger_total(data_dir=None):
    """(total contacts, historical contacts, last request ts or None). A contact = one `request` record (historical ones included)."""
    rows = ledger_read(data_dir)
    req = [r for r in rows if r.get("event") == "request"]
    return len(req), sum(1 for r in req if r.get("historical")), (max((r.get("ts") or "" for r in req), default=None) or None)


def note_real_request(url, data_dir=None, method="GET", purpose="page read", resource_type=None):
    """Count a request that is about to go to a NON-loopback host, in the budget DB AND in the append-only ledger (host only: never a URL, body or
    text). Written BEFORE the request leaves; if the ledger cannot be written the request is refused. Returns the record id (None for loopback)."""
    from core import request_budget
    host = urlparse(url or "").hostname
    if is_loopback_host(host):
        return None
    rid = secrets.token_hex(6)
    ledger_append(data_dir, {"event": "request", "id": rid, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "phase": os.environ.get("DARKWATCH_LEDGER_PHASE", "live"),
                             "purpose": purpose, "method": method, "host": (host or "")[:100], "historical": False,
                             "resource_type": str(resource_type or "unknown")[:20]})                      # D-072: the TYPE only (document / stylesheet / script / xhr ...), never a URL or query
    request_budget.record_real(data_dir, resource_type=str(resource_type or "unknown")[:20])
    return rid


def ledger_breakdown(data_dir=None, phase=None):
    """D-072/D-073: {'documents': n, 'subresources': n, 'unknown_type': n (rows written before the type was recorded), 'by_type': {...}, 'tripwires': n}.
    A DOCUMENT read is the unit of the pilot / hourly / daily caps; the other types are only guarded by the tripwires."""
    rows = ledger_read(data_dir)
    if phase is not None:                       # D-083: only the lines of one phase / session (`session:<id>`); response lines carry no phase and are not counted anyway
        rows = [r for r in rows if r.get("phase") == phase]
    by_type = {}
    for r in rows:
        if r.get("event") == "request":
            t = r.get("resource_type") or "unknown"
            by_type[t] = by_type.get(t, 0) + 1
    docs = by_type.get("document", 0)
    unknown = by_type.get("unknown", 0)
    return {"documents": docs, "subresources": sum(by_type.values()) - docs - unknown, "unknown_type": unknown, "by_type": by_type,
            "tripwires": sum(1 for r in rows if r.get("event") == "tripwire")}


def last_session(data_dir=None):
    """The content of SESSION_DONE.flag (session id, closed_at, reason, numbers) or None."""
    try:
        done = json.loads((_base(data_dir) / SESSION_DONE_FLAG).read_text(encoding="utf-8"))
        return done if isinstance(done, dict) else None
    except (OSError, ValueError):
        return None


def real_site_summary(data_dir=None):
    """D-077 (Monitor page): the real-site contact numbers, each named for what it is. Never raises (a missing ledger gives available=False).
    historical = the phase-6 contacts of 2026-10-17; requests = every other ledger request line; documents = the pilot's DOCUMENT reads (the counter the caps use);
    subresources = typed non-document lines when the type was recorded (D-072 on), otherwise requests - documents (inferred: css / js a browser loads with a page)."""
    from core import request_budget
    try:
        total, historical, last = ledger_total(data_dir)
        b = ledger_breakdown(data_dir)
    except LedgerError:
        return {"available": False}
    requests = total - historical
    pilot_docs = request_budget.total_used(data_dir, "pilot")
    typed_other = sum(n for t, n in b["by_type"].items() if t not in ("document", "unknown"))
    if b["documents"] or typed_other:
        documents, subs, inferred = b["documents"], typed_other, False
    else:
        documents, subs, inferred = pilot_docs, max(0, requests - pilot_docs), True
    return {"available": True, "historical": historical, "requests": requests, "documents": documents, "subresources": subs, "inferred": inferred,
            "pilot_documents": pilot_docs, "pilot_cap": config.PILOT_MAX_REQUESTS, "tripwires": b["tripwires"], "last": last,
            "pilot_done": (_base(data_dir) / DONE_FLAG).exists()}


def note_real_response(data_dir, rid, status):
    """Second line of the ledger for a contact: the status CLASS only (2xx / 3xx / 4xx / 5xx / error)."""
    if rid is None:
        return
    cls = f"{int(status) // 100}xx" if isinstance(status, int) and 100 <= status < 600 else "error"
    try:
        ledger_append(data_dir, {"event": "response", "id": rid, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "status_class": cls})
    except LedgerError:
        pass            # the REQUEST line already exists; a missing status class never blocks anything
