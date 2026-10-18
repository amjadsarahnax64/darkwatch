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
    """Local ports that are never a request target: the owner's proxies (8080, 8081) and this project's dashboard."""
    return {8080, 8081, config.DASHBOARD_PORT}


def real_host():
    """Hostname of SITE_REAL_BASE_URL (the only host the sample-capture mode may touch), or None."""
    from dotenv import load_dotenv
    load_dotenv(config.ROOT / ".env")
    return urlparse(os.environ.get(REAL_URL_ENV, "")).hostname


def gate_open(data_dir=None):
    base = Path(data_dir) if data_dir is not None else config.DATA_DIR
    return (base / GATE_FLAG).exists() and not (base / DONE_FLAG).exists()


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
