"""The ONE site-access layer: fetch_page() and the browser session behind it.

Every site request (read, reply, login POST) goes through fetch_page(), in this order:
  1. BLOCKED.flag startup guard   2. real-site guard   3. kill switch (replies)
  4. rate limiter wait_turn       5. the request itself   6. block detector on the response.
Playwright is imported ONLY here (plus login_manual / capture_samples / check_system_deps).

Guard details: Playwright route handlers do not see redirect hops, so every request is fetched
with max_redirects=0 and each Location is re-checked before the browser follows it. POSTs go
through the API request context with the same manual hop check. Images, media and fonts are
aborted (leak images and links are never fetched by the browser). External non-document
sub-resources are aborted silently; a navigation to a refused host raises RealSiteRefused.
"""
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from core import analysis_mode, block_detector, config, rate_limiter, request_budget, site_guard
from core.site_guard import RealSiteRefused

log = logging.getLogger(__name__)
MAX_REDIRECT_HOPS = 5
ABORTED_RESOURCE_TYPES = {"image", "media", "font", "ping", "websocket", "eventsource", "manifest", "texttrack"}
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
NAV_TIMEOUT_MS = 30000


class SwitchOff(RuntimeError):
    """A reply was attempted while the auto-reply switch is off or killed."""


@dataclass
class FetchResult:
    status: int
    url: str
    final_url: str
    html: str
    redirects: list = field(default_factory=list)
    subresources: int | None = None       # D-109: css/js/xhr requests the page triggered (loopback ones included), None when not measured
    ledger_id: str | None = None          # D-109: ledger id of the (last) main document
    headers: dict = field(default_factory=dict)      # D-111: the selected response headers of the (last) main document (block_detector.safe_headers: no cookies / locations)


ASSET_BASELINE = {"max": 0}               # D-109: the most sub-resources any page of THIS process loaded: "zero assets" is abnormal only after a page with assets was seen


class BrowserSession:
    """One headless/visible chromium context, optionally loaded from a storage_state file."""

    def __init__(self, session_path=None, headless=True):
        self.session_path = Path(session_path) if session_path else None
        self.headless = headless
        self._pw = self._browser = self.context = None
        self.violations = []
        self.size_errors = []

    def __enter__(self):
        analysis_mode.refuse_site("a browser session")      # D-107
        self._pw = sync_playwright().start()
        # L6-01: WebRTC sends UDP (STUN/ICE) straight from the browser process, past context.route; both measures are applied
        self._browser = self._pw.chromium.launch(headless=self.headless, args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
        state = None
        if self.session_path and self.session_path.is_file():
            try:
                state = json.loads(self.session_path.read_text(encoding="utf-8"))
            except ValueError:
                state = None  # corrupt session file: start logged out, auth.py reports it
        # service workers could issue requests outside the route guard; WebSockets never reach
        # context.route, so they are intercepted and never connected to a server (the handler does
        # not call connect_to_server, so no WebSocket traffic leaves the browser)
        options = {"service_workers": "block", "accept_downloads": False}  # L6-04: a page can never make the browser save a file
        self.context = self._browser.new_context(storage_state=state, **options) if state else self._browser.new_context(**options)
        self.context.route_web_socket("**/*", lambda ws: None)
        self.context.add_init_script("try { delete window.RTCPeerConnection; delete window.webkitRTCPeerConnection; } catch (e) {}")
        return self

    def __exit__(self, *exc):
        for closer in (lambda: self.context.close(), lambda: self._browser.close(), lambda: self._pw.stop()):
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass

    def save_state(self, path=None):
        target = Path(path) if path else self.session_path
        target.parent.mkdir(parents=True, exist_ok=True)
        old_umask = os.umask(0o077)          # the file is CREATED 0600 (cookies = the logged-in account), not chmod-ed afterwards
        try:
            self.context.storage_state(path=str(target))
        finally:
            os.umask(old_umask)
        target.chmod(0o600)  # cookies = the logged-in account
        try:
            from core import relogin
            relogin.write_meta(target)       # D-086: creation time + cookie NAMES and EXPIRY TIMES (never values) next to the file
        except Exception:  # noqa: BLE001 - metadata is a convenience; the session itself is saved
            pass
        return target


def _is_main_document(request, is_nav):
    """True for the top-level page navigation (and its redirects); an iframe or any other resource type is a sub-resource."""
    if request.resource_type != "document" or not is_nav:
        return False
    frame = getattr(request, "frame", None)
    return getattr(frame, "parent_frame", None) is None


def _tripwire(state, data_dir):
    """D-073: None while the request may go out, else the reason it must be aborted. `state` belongs to ONE document (one fetch_page): more than
    SUBRESOURCE_MAX_PER_DOCUMENT sub-resources for it, or more than SUBRESOURCE_MAX_PER_HOUR per rolling hour (all documents), and the rest are aborted."""
    state["sub"] += 1
    if state["sub"] > config.SUBRESOURCE_MAX_PER_DOCUMENT:
        return "per_document"
    try:
        request_budget.charge(data_dir, "subresource", hour_cap=config.SUBRESOURCE_MAX_PER_HOUR, day_cap=10**9)
    except request_budget.BudgetExhausted:
        return "per_hour"
    return None


def _log_tripwire(state, reason, data_dir):
    state["aborted"] += 1
    try:
        request_budget.bump_total(data_dir, "subresource_aborted")
    except Exception:  # noqa: BLE001 - a counter problem never changes the decision (the request is aborted anyway)
        pass
    if reason in state["logged"]:
        return
    state["logged"].add(reason)
    limit = config.SUBRESOURCE_MAX_PER_DOCUMENT if reason == "per_document" else config.SUBRESOURCE_MAX_PER_HOUR
    log.warning("sub-resource tripwire (%s, limit %s): the rest are aborted", reason, limit)
    site_guard.ledger_append(data_dir, {"event": "tripwire", "phase": os.environ.get("DARKWATCH_LEDGER_PHASE", "live"), "kind": reason, "limit": limit, "sub_requests_seen": state["sub"],
                                        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})


def _install_route_guard(session, data_dir, sample_mode, allow_login_post):
    state = {"sub": 0, "aborted": 0, "main": 0, "logged": set(), "seen_sub": 0}     # one document = one fetch_page = one handler
    session.main_headers, session.main_rid = {}, None                     # D-112 audit L1: nothing of a previous page on a shared session (a stale rate-limit header must not fake a block)
    session.route_state = state                                           # D-107: the block evidence reports how many sub-resources the page loaded

    def handler(route):
        request = route.request
        url, method = request.url, request.method
        if request.resource_type in ABORTED_RESOURCE_TYPES:     # images / media / fonts ...: aborted BEFORE anything is checked, logged or sent
            route.abort()
            return
        is_nav = request.is_navigation_request()
        main = _is_main_document(request, is_nav)
        if not main:
            state["seen_sub"] += 1                                       # D-109: counted for loopback too (the mock) so the baseline logic can be tested
        try:
            site_guard.check_url_allowed(url, method, data_dir=data_dir, sample_mode=sample_mode,
                                         allow_login_post=allow_login_post)
            if main and not site_guard.is_loopback_host(urlparse(url).hostname):
                state["main"] += 1
                if state["main"] > 1 + config.MAIN_DOCUMENT_MAX_HOPS:      # redirects / JS or meta-refresh navigations are not extra document reads: they are bounded per read
                    if "navigations" not in state["logged"]:
                        state["logged"].add("navigations")
                        site_guard.ledger_append(data_dir, {"event": "tripwire", "phase": os.environ.get("DARKWATCH_LEDGER_PHASE", "live"), "kind": "navigations",
                                                            "limit": 1 + config.MAIN_DOCUMENT_MAX_HOPS, "sub_requests_seen": state["main"], "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                    route.abort()
                    return
            if not main and not site_guard.is_loopback_host(urlparse(url).hostname):
                reason = _tripwire(state, data_dir)
                if reason:
                    _log_tripwire(state, reason, data_dir)
                    route.abort()
                    return
            rtype = "document" if main else ("subdocument" if request.resource_type == "document" else request.resource_type)
            rid = site_guard.note_real_request(url, data_dir, method, "sample capture" if sample_mode else "page read", rtype)
            if main:
                session.main_rid = rid                                    # D-107: the ledger id of the (last) main document, for the block evidence
            headers = {**request.headers, "accept-encoding": "identity"}  # no compression: the size on the wire is the real size
            response = route.fetch(max_redirects=0, headers=headers, timeout=NAV_TIMEOUT_MS)
            site_guard.note_real_response(data_dir, rid, response.status)
            if main:
                session.main_headers = block_detector.safe_headers(getattr(response, "headers", None))      # D-111: kept for the evidence / Retry-After of an error page
            # D-089 (found by the real-Chromium test): a fulfilled 3xx makes Chromium follow the NEXT hops itself, outside this handler - unchecked, unledgered, uncapped. So every redirect
            # is followed HERE: each hop's target passes the guard, is ledgered, and counts against MAIN_DOCUMENT_MAX_HOPS; only the final non-redirect answer is handed to the browser.
            current, hops = url, 0
            while response.status in REDIRECT_STATUSES and response.headers.get("location"):
                hops += 1
                if hops > config.MAIN_DOCUMENT_MAX_HOPS:
                    if "redirects" not in state["logged"]:
                        state["logged"].add("redirects")
                        site_guard.ledger_append(data_dir, {"event": "tripwire", "phase": os.environ.get("DARKWATCH_LEDGER_PHASE", "live"), "kind": "redirects",
                                                            "limit": config.MAIN_DOCUMENT_MAX_HOPS, "sub_requests_seen": hops, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                    route.abort()
                    return
                if method != "GET" and response.status in (307, 308):       # audit H1: these would replay the body to the new target: fail closed
                    route.abort()
                    return
                current = urljoin(current, response.headers["location"])
                site_guard.check_url_allowed(current, "GET", data_dir=data_dir, sample_mode=sample_mode, allow_login_post=allow_login_post)
                if not main and not site_guard.is_loopback_host(urlparse(current).hostname):
                    reason = _tripwire(state, data_dir)                      # audit M1: a sub-resource's redirect hops count against the sub-resource tripwire too
                    if reason:
                        _log_tripwire(state, reason, data_dir)
                        route.abort()
                        return
                rid = site_guard.note_real_request(current, data_dir, "GET", "sample capture" if sample_mode else "page read", rtype)
                if method == "GET":
                    kwargs, hop_headers = {}, headers
                else:       # 301 / 302 / 303 turn a POST into a GET WITHOUT the body, as a browser does
                    kwargs = {"method": "GET", "post_data": ""}
                    hop_headers = {k: v for k, v in headers.items() if k.lower() not in ("content-length", "content-type")}
                response = route.fetch(url=current, max_redirects=0, headers=hop_headers, timeout=NAV_TIMEOUT_MS, **kwargs)
                site_guard.note_real_response(data_dir, rid, response.status)
                if main:
                    session.main_headers = block_detector.safe_headers(getattr(response, "headers", None))
            if main:
                session.main_final_url = current                       # the browser still shows the first URL; fetch_page reports THIS one (the login-redirect rule needs it)
            try:
                _check_size(response)  # headers first (a compressed bomb is refused before its body is touched)
                _check_size(response, response.body())  # chunked answers declare no length: judge the bytes in hand too
            except ResponseTooLarge as exc:
                if is_nav:
                    session.size_errors.append(str(exc))
                route.abort()
                return
            route.fulfill(response=response)
        except (RealSiteRefused, site_guard.LedgerError) as exc:
            if is_nav:
                session.violations.append(str(exc))
            route.abort()
        except PlaywrightError:
            route.abort()
    session.context.route("**/*", handler)


def guard_session(session, data_dir=None, sample_mode=False, allow_login_post=False):
    """Install the real-site route guard on a session (used by login_manual and capture_samples)."""
    _install_route_guard(session, data_dir, sample_mode, allow_login_post)


def _post_with_hops(session, url, data, data_dir, sample_mode, allow_login_post, write_ok=False):
    """POST through the API context; follow redirects manually, re-checking every hop."""
    analysis_mode.refuse_site("a fetch")        # D-107
    hops, method, current, form = [], "POST", url, data
    for _ in range(MAX_REDIRECT_HOPS + 1):
        site_guard.check_url_allowed(current, method, data_dir=data_dir, sample_mode=sample_mode,
                                     allow_login_post=allow_login_post, write_ok=write_ok)
        rid = site_guard.note_real_request(current, data_dir, method, "login/reply POST" if method == "POST" else "page read", "api")
        if method == "POST":
            response = session.context.request.post(current, form=form, max_redirects=0, headers={"accept-encoding": "identity"})
        else:
            response = session.context.request.get(current, max_redirects=0, headers={"accept-encoding": "identity"})
        site_guard.note_real_response(data_dir, rid, response.status)
        location = response.headers.get("location")
        if response.status in (307, 308) and method == "POST":
            if location:  # a hostile target is still reported as a guard refusal first
                site_guard.check_url_allowed(urljoin(current, location), "POST", data_dir=data_dir, sample_mode=sample_mode, allow_login_post=allow_login_post, write_ok=write_ok)
            raise UnsafeRedirect(f"POST answered HTTP {response.status}: not replayed")
        if response.status in REDIRECT_STATUSES and location:
            hops.append(current)
            current = urljoin(current, location)
            if response.status in (301, 302, 303):
                method, form = "GET", None
            continue
        _check_size(response)
        body = response.body()
        _check_size(response, body)
        return response.status, current, body.decode("utf-8", "replace"), hops
    raise RealSiteRefused("too many redirects")


MAX_RESPONSE_BYTES = 8_000_000  # a page larger than this is never parsed (L2-06 / L5-08): forum pages are a few hundred KB


class ResponseTooLarge(RuntimeError):
    """A response was refused for its size / compression (gzip bomb, huge page): an item failure, never content."""


def _check_size(response, body=None):
    """Refuse compressed answers (we ask for identity: a server that compresses anyway may be sending a bomb) and anything over the cap.
    The size is judged from the headers first, and from the bytes already in hand second."""
    encoding = (response.headers.get("content-encoding") or "").strip().lower()
    if encoding and encoding != "identity":
        raise ResponseTooLarge(f"compressed answer refused (content-encoding {encoding[:20]})")
    try:
        declared = int(response.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_RESPONSE_BYTES:
        raise ResponseTooLarge(f"response declares {declared} bytes (cap {MAX_RESPONSE_BYTES})")
    if body is not None and len(body) > MAX_RESPONSE_BYTES:
        raise ResponseTooLarge(f"response has {len(body)} bytes (cap {MAX_RESPONSE_BYTES})")


class UnsafeRedirect(RuntimeError):
    """A POST was answered with 307/308 (which means: send the same POST again). It is never replayed (L6-08): one logical reply must
    be exactly one POST. The caller treats it as 'sent, result unknown' (fail closed)."""


class SiteRequestError(RuntimeError):
    """A browser-level failure (connection refused, timeout, target closed) with a message that cannot contain cookies or headers."""


def _safe_error_text(exc):
    first = (str(exc).strip().splitlines() or [""])[0]  # the call log (headers, cookies) starts on the lines after the first
    first = re.sub(r"(?i)(cookie|authorization|set-cookie)\s*[:=]\s*\S+", r"\1: [removed]", first)
    return f"{type(exc).__name__}: {first[:200]}"


class HttpStatusError(RuntimeError):
    """A read answered with an HTTP error status (404/5xx ...): an item / cycle failure, never an empty page (L5-02). D-111: it carries the status and the Retry-After (seconds, capped)
    so the scheduler can stop after repeated 5xx cycles and wait at least as long as the site asked."""

    def __init__(self, message, status=None, retry_after_s=None):
        super().__init__(message)
        self.status, self.retry_after_s = status, retry_after_s


def require_ok(result):
    """Reads must not treat an error page as content: raise on status >= 400 (a 403/429 was already stopped as a block)."""
    if result.status >= 400 or result.status == 0:
        raise HttpStatusError(f"HTTP {result.status}", status=result.status, retry_after_s=block_detector.retry_after_seconds(getattr(result, "headers", None)))
    return result


_DEFAULT_MONITORS = {}


def _default_monitor(data_dir):
    """ONE strict monitor per data dir and process (the first 403/429 blocks, like the live monitor). Building a new monitor for every
    request forgot the 403/429 streak, so backfill / replies never stopped on 403 or 429 (L5-01, CRITICAL)."""
    key = str(data_dir)
    if key not in _DEFAULT_MONITORS:
        _DEFAULT_MONITORS[key] = block_detector.BlockMonitor(data_dir=data_dir, detector=block_detector.BlockDetector(status_streak_limit=0))
    return _DEFAULT_MONITORS[key]


MAX_IMAGE_BYTES = 8_000_000
IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


class NotAnImage(RuntimeError):
    """The answer is not an allowed image type or is too large: nothing is saved."""


def fetch_image_bytes(url, *, session=None, session_path=None, data_dir=None, monitor=None, headless=True, logged_in=True):
    """GET one image through the same safety chain as a page (flags, site guard, limiter + budget, block detector, size cap).
    Returns (bytes, extension). Only png/jpeg/gif/webp up to MAX_IMAGE_BYTES; anything else raises NotAnImage / HttpStatusError."""
    analysis_mode.refuse_site("a fetch")        # D-107
    block_detector.guard_all_flags(data_dir)
    site_guard.check_url_allowed(url, "GET", data_dir=data_dir)
    if site_guard.active_session() and not site_guard.is_loopback_host(urlparse(url).hostname):
        rate_limiter.require_session_cap(site_guard.active_session())
    monitor = monitor or _default_monitor(data_dir)
    rate_limiter.wait_turn("read")
    block_detector.guard_all_flags(data_dir)
    own = session is None
    session = session or BrowserSession(session_path, headless=headless)
    if own:
        session.__enter__()
    try:
        rid = site_guard.note_real_request(url, data_dir, "GET", "image fetch", "image")
        try:
            response = session.context.request.get(url, max_redirects=0, headers={"accept-encoding": "identity"})
        except PlaywrightError as exc:
            site_guard.note_real_response(data_dir, rid, None)
            raise SiteRequestError(_safe_error_text(exc)) from None
        site_guard.note_real_response(data_dir, rid, response.status)
        monitor.check({"status": response.status, "url": url, "final_url": url, "html": "", "logged_in": logged_in})
        if response.status >= 400 or response.status in REDIRECT_STATUSES:
            raise HttpStatusError(f"HTTP {response.status}")
        kind = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
        if kind not in IMAGE_TYPES:
            raise NotAnImage(f"content type {kind[:30]!r} is not an allowed image type")
        _check_size(response)
        body = response.body()
        if len(body) > MAX_IMAGE_BYTES:
            raise NotAnImage(f"image larger than {MAX_IMAGE_BYTES} bytes")
        return body, IMAGE_TYPES[kind]
    finally:
        if own:
            session.__exit__(None, None, None)


def fetch_page(url, *, kind="read", method="GET", data=None, session=None, session_path=None, headless=True,
               logged_in=False, data_dir=None, monitor=None, sample_mode=False, allow_login_post=False, pace=True):
    """Fetch one page through the full safety chain and return a FetchResult.

    kind: 'read' (2-5 s spacing) or 'reply' (5-15 s). Raises BlockedError on a block,
    RealSiteRefused when the guard refuses a host, SwitchOff for a reply while the switch is off.
    """
    analysis_mode.refuse_site("fetch_page")        # D-107: analysis-only mode never fetches, not even from the mock
    method = method.upper()
    block_detector.guard_all_flags(data_dir)
    site_guard.check_url_allowed(url, method, data_dir=data_dir, sample_mode=sample_mode,
                                 allow_login_post=allow_login_post, write_ok=(kind == "reply"))
    if site_guard.active_session() and not site_guard.is_loopback_host(urlparse(url).hostname):
        rate_limiter.require_session_cap(site_guard.active_session())      # D-086: no real-site read outside the session counters and caps
    if kind == "reply" and config.is_killed("reply"):
        raise SwitchOff("KILL_REPLY.flag exists")
    if kind == "reply" and not site_guard.is_loopback_host(urlparse(url).hostname) and not config.reply_allowed():
        raise SwitchOff("auto-reply switch is off for a real host")  # mock replies are always allowed (tests)
    monitor = monitor or _default_monitor(data_dir)
    if pace:  # a caller that already took its turn (the reply layer takes wait_turn('reply') itself) passes pace=False
        rate_limiter.wait_turn(kind)
    block_detector.guard_all_flags(data_dir)  # a flag that appeared while we waited for our turn stops this request too

    own = session is None
    session = session or BrowserSession(session_path, headless=headless)
    if own:
        session.__enter__()
    try:
        session.violations.clear()
        session.size_errors.clear()
        session.main_final_url = None
        if method == "GET":
            _install_route_guard(session, data_dir, sample_mode, allow_login_post)
            page = session.context.new_page()
            try:
                try:
                    response = page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                except PlaywrightError:
                    if session.violations:
                        raise RealSiteRefused(session.violations[0]) from None
                    if session.size_errors:
                        raise ResponseTooLarge(session.size_errors[0]) from None
                    raise
                if session.size_errors:
                    raise ResponseTooLarge(session.size_errors[0])
                if session.violations:
                    raise RealSiteRefused(session.violations[0])
                result_html, final_url = page.content(), (getattr(session, "main_final_url", None) or page.url)
            finally:
                page.close()
                session.context.unroute("**/*")
            status = response.status if response else 0
            result = FetchResult(status, url, final_url, result_html)
            seen = (getattr(session, "route_state", None) or {}).get("seen_sub")
            result.subresources, result.ledger_id = seen, getattr(session, "main_rid", None)
            result.headers = dict(getattr(session, "main_headers", None) or {})
            if isinstance(seen, int):
                ASSET_BASELINE["max"] = max(ASSET_BASELINE["max"], seen)
        elif method == "POST":
            status, final_url, html, hops = _post_with_hops(session, url, data, data_dir, sample_mode, allow_login_post, kind == "reply")
            result = FetchResult(status, url, final_url, html, hops)
        else:
            raise ValueError(f"unsupported method {method}")
        if method == "GET" and (result.status >= 400 or result.status == 0):          # D-111: evidence of EVERY 4xx / 5xx document response, block or not (before the monitor may stop everything)
            try:
                ev = block_detector.http_evidence(result.html, result.status, result.headers, {"final_url": result.final_url, "url": url, "ledger_id": result.ledger_id, "subresources": result.subresources})
                block_detector.write_evidence(ev, None, data_dir=data_dir, tag=f"http{result.status}")
            except Exception:  # noqa: BLE001 - the evidence is a convenience; the read must go on to the block check
                pass
        monitor.check({"status": result.status, "url": url, "final_url": result.final_url, "headers": result.headers,
                       "html": result.html, "logged_in": logged_in, "ledger_id": getattr(session, "main_rid", None),
                       "subresources": (getattr(session, "route_state", None) or {}).get("sub")})
        return result
    except PlaywrightError as exc:
        raise SiteRequestError(_safe_error_text(exc)) from None  # L2-10: the browser's call log contains the request headers (cookies)
    finally:
        if own:
            session.__exit__(None, None, None)
