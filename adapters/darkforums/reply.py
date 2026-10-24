"""The ONLY module that writes to the forum: one neutral reply to unlock a thread's hidden content.

Everything fails CLOSED. A reply is attempted only when ALL hold (any failure = refused, nothing sent):
  * the leak is `queued` and no successful reply to this thread exists (one reply per thread, ever);
  * the hidden-content structure is KNOWN (selectors hidden_content_css + revealed_content_css configured, D-027);
    on a REAL host additionally: pilot gate open, auto-reply switch on, not killed, the four wordings approved by the
    owner (hash-bound);
  * pacing (decision 18): hourly cap, first-hour ramp, daily cap; random 60-180 s pause after 8-12 replies is taken by
    the queue runner; every reply takes wait_turn('reply') (5-15 s gap) and passes the block detector;
  * the thread page really shows the hidden-content placeholder (no placeholder: no reply, nothing to unlock).
A refusal marks the leak needs_manual_attention and writes a dashboard alert (never Discord). The result of a
reply is stored in raw_leaks.hidden_body_text_raw / hidden_links_raw / reply_status (the only columns allowed to
change) and leaks.hidden_content_status; hidden links go to the agent's quarantine table as text, never opened.
"""
import json
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from adapters.darkforums import selectors
from core import agent_db, block_detector, checkpoints, config, fetch, rate_limiter, reply_filter, reply_variants, site_guard
from core.request_budget import BudgetExhausted
from core.site_guard import RealSiteRefused

MAX_HIDDEN_CHARS = 50000  # stored hidden text is capped (hostile / huge pages)
MAX_HIDDEN_LINKS = 200
from core.urltext import URL_IN_TEXT, find_urls, safe_urljoin  # noqa: E402,F401


@dataclass
class ReplyResult:
    sent: bool
    status: str  # revealed | refused | deferred | failed | no_hidden_content
    reason: str = ""
    variant: str | None = None


def _now():
    return datetime.now(timezone.utc)


def _stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def structure_known(sel):
    return bool(sel.get("hidden_content_css")) and bool(sel.get("revealed_content_css"))


def _flag_attention(conn, leak, reason):
    """Fail-closed refusal: mark the leak for the owner and raise ONE dashboard alert per reason and day (no Discord)."""
    with conn:
        conn.execute("UPDATE leaks SET needs_manual_attention = 1, reply_note = ? WHERE id = ?", (reason[:300], leak["id"]))
    key = f"reply_alert:{reason[:60]}:{_now():%Y-%m-%d}"
    if checkpoints.get(conn, key) is None:
        checkpoints.set(conn, key, "1")
        with conn:
            conn.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (?, 'script_stopped', 'normal', ?, ?)",
                         (leak["id"], f"reply refused (needs manual attention): {reason}"[:300], _stamp(_now())))


def _refuse(conn, leak, reason, attention=True):
    if attention:
        _flag_attention(conn, leak, reason)
    return ReplyResult(False, "refused", reason)


def _attempts(conn, real_host):
    """Reply attempts (successful AND failed: a failing site must not get uncapped POSTs) of the same host class only,
    so mock replies never count against the real site's caps and vice versa. Rows without a leak count for both."""
    rows = conn.execute("SELECT s.performed_at, l.raw_url FROM site_interactions s LEFT JOIN leaks l ON l.id = s.leak_id "
                        "WHERE s.action_type = 'reply' AND s.status IN ('success', 'failed')").fetchall()
    return [r[0] for r in rows if not r[1] or (not site_guard.is_loopback_host(urlparse(r[1]).hostname)) == real_host]


def _in_flight(conn, real_host):
    """Claims that have no recorded outcome yet (a reply POST that is happening right now in another process, or one that died): they COUNT as
    attempts, so two runners cannot both slip under the cap (L6-10)."""
    rows = conn.execute("SELECT c.claimed_at, l.raw_url FROM reply_claims c LEFT JOIN leaks l ON l.id = c.leak_id WHERE NOT EXISTS "
                        "(SELECT 1 FROM site_interactions s WHERE s.site_id = c.site_id AND s.thread_id = c.thread_id AND s.action_type = 'reply')").fetchall()
    return [r[0] for r in rows if not r[1] or (not site_guard.is_loopback_host(urlparse(r[1]).hostname)) == real_host]


def check_caps(conn, now=None, real_host=False, include_in_flight=False):
    """Decision-18 caps from site_interactions. Returns a reason string when a cap is hit, else None."""
    now = now or _now()
    stamps = _attempts(conn, real_host) + (_in_flight(conn, real_host) if include_in_flight else [])
    count = lambda since: sum(1 for t in stamps if t >= _stamp(since))  # noqa: E731
    first = min(stamps) if stamps else None
    try:
        first_dt = datetime.strptime(first, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) if first else None
    except ValueError:  # one malformed timestamp must not break the page or the caps: fall back to the stricter ramp
        first_dt = None
    in_first_hour = first_dt is None or now - first_dt < timedelta(hours=1)
    hour_limit = config.REPLY_FIRST_HOUR_MAX if in_first_hour else config.REPLY_MAX_PER_HOUR
    if count(now - timedelta(hours=1)) >= hour_limit:
        return f"hourly cap reached ({hour_limit}{', first-hour ramp' if in_first_hour else ''})"
    if count(now - timedelta(days=1)) >= config.REPLY_MAX_PER_DAY:
        return f"daily cap reached ({config.REPLY_MAX_PER_DAY})"
    return None


def _post(sender, url, pre_html, variant, thread_id):
    import inspect
    params = inspect.signature(sender.post_reply).parameters
    if "thread_id" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return sender.post_reply(url, pre_html, variant, thread_id=thread_id)
    return sender.post_reply(url, pre_html, variant)


def _claim_within_caps(conn, site_id, thread_id, leak_id, now, real_host):
    """Returns (rows claimed, cap reason). Reading the caps (including claims still in flight) and inserting the claim happen under one
    BEGIN IMMEDIATE write lock, so concurrent runners are serialised and the sum can never exceed a cap."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        reason = check_caps(conn, now, real_host, include_in_flight=True)
        if reason:
            conn.execute("ROLLBACK")
            return 0, reason
        claimed = conn.execute("INSERT OR IGNORE INTO reply_claims (site_id, thread_id, leak_id, claimed_at) VALUES (?, ?, ?, ?)",
                               (site_id, thread_id, leak_id, _stamp(_now()))).rowcount
        conn.execute("COMMIT")
        return claimed, None
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _extract_hidden(html, base_url, sel):
    soup = BeautifulSoup(html, "html.parser")
    for css in sel["revealed_content_css"]:
        node = soup.select_one(css)
        if node:
            links = [j for j in (safe_urljoin(base_url, a["href"]) for a in node.find_all("a", href=True)) if j]          # a hostile href never aborts the reveal (audit P3-H1)
            links += [u for u in find_urls(node.get_text(" ")) if u not in links]
            images = [j for j in (safe_urljoin(base_url, i["src"]) for i in node.select("img[src]")) if j]
            text = "\n".join(line.strip() for line in node.get_text("\n").splitlines() if line.strip())
            return text, sorted(set(links)), sorted(set(images))
    return None


def _has_placeholder(html, sel):
    soup = BeautifulSoup(html, "html.parser")
    return any(soup.select_one(css) for css in sel["hidden_content_css"])


def send_reply(conn, leak_id, *, sender, sel=None, data_dir=None, now=None, rng=random, variants_path=None, real_sel=None):
    """Try to unlock one queued leak with a neutral reply. Never raises for an item problem; a BlockedError (block /
    CAPTCHA) propagates on purpose: it stops everything."""
    leak = conn.execute("SELECT * FROM leaks WHERE id = ?", (leak_id,)).fetchone()
    if leak is None or leak["hidden_content_status"] != reply_filter.QUEUED:
        return ReplyResult(False, "refused", "leak is not queued")
    thread_id, url, site_id = leak["external_id"], leak["raw_url"], leak["site_id"]
    if conn.execute("SELECT 1 FROM site_interactions WHERE site_id = ? AND thread_id = ? AND action_type = 'reply' AND status = 'success'",
                    (site_id, thread_id)).fetchone():
        if leak["hidden_content_status"] == reply_filter.QUEUED:
            # L1-03: the reply went out but the reveal was never stored (crash between the two steps): never POST again, but do not
            # leave the leak queued and invisible - mark it failed and tell the owner to check the thread by hand.
            _mark_failed(conn, leak, "reply was sent earlier but its reveal was never stored: check the thread by hand")
            _flag_attention(conn, leak, "reply was sent earlier but its reveal was never stored: check the thread by hand")
        return ReplyResult(False, "refused", "a reply to this thread already exists (never twice)")
    if conn.execute("SELECT 1 FROM reply_claims WHERE site_id = ? AND thread_id = ?", (site_id, thread_id)).fetchone():
        return _refuse(conn, leak, "an earlier reply attempt on this thread may have been sent (claim without result): manual review")
    if not url:
        return _refuse(conn, leak, "leak has no thread URL")
    real_host = not site_guard.is_loopback_host(urlparse(url).hostname)
    # The structure is chosen by the LEAK's host, never by the caller: a real host only ever uses the configured real
    # selectors (empty today = refused); the mock pair is honoured for loopback URLs only (D-027).
    sel = (real_sel if real_sel is not None else selectors.load()) if real_host else (sel if sel is not None else selectors.load())
    if not structure_known(sel):
        return _refuse(conn, leak, "hidden-content structure unknown (selectors not configured): never reply blindly")
    if real_host:
        if not site_guard.gate_open(data_dir):
            return _refuse(conn, leak, "pilot gate closed for a real host", attention=False)
        if urlparse(url).hostname != site_guard.real_host():  # L6-07: a scraped URL never decides where a reply goes
            return _refuse(conn, leak, "thread URL host is not the configured forum host")
        if not config.reply_allowed():
            return _refuse(conn, leak, "auto-reply switch off or killed", attention=False)
        if not reply_variants.is_approved(variants_path):
            return _refuse(conn, leak, "reply wordings not approved by the owner")
    elif config.is_killed("reply"):
        return _refuse(conn, leak, "KILL_REPLY.flag exists", attention=False)
    block_detector.guard_startup(data_dir)
    capped = check_caps(conn, now, real_host)
    if capped:
        return ReplyResult(False, "deferred", capped)

    try:
        pre_html = sender.fetch(url)
        if not _has_placeholder(pre_html, sel):  # nothing to unlock: do not reply for nothing
            with conn:
                conn.execute("UPDATE leaks SET hidden_content_status = 'not_applicable', reply_note = 'no hidden-content placeholder on the page' WHERE id = ?",
                             (leak_id,))
            return ReplyResult(False, "no_hidden_content", "thread shows no hidden-content placeholder")
        used = [r[0] for r in conn.execute("SELECT reply_variant FROM site_interactions WHERE site_id = ? AND thread_id = ?", (site_id, thread_id))]
        variant = reply_variants.choose(used, rng)
        claimed, capped_now = _claim_within_caps(conn, site_id, thread_id, leak_id, now, real_host)  # cap check + claim in ONE immediate transaction (L6-10)
        if capped_now:
            return ReplyResult(False, "deferred", capped_now)
        if claimed == 0:
            return _refuse(conn, leak, "an earlier reply attempt on this thread may have been sent (claim without result): manual review")
        rate_limiter.wait_turn("reply")  # 5-15 s gap, shared with every other reader/replier
        _post(sender, url, pre_html, variant, thread_id)
    except (block_detector.BlockedError, RealSiteRefused, BudgetExhausted):
        raise
    except Exception as exc:  # noqa: BLE001 - one failed reply never stops the batch
        _record(conn, site_id, leak_id, thread_id, None, "failed")
        _mark_failed(conn, leak, f"reply failed: {type(exc).__name__}")
        return ReplyResult(False, "failed", type(exc).__name__)
    _record(conn, site_id, leak_id, thread_id, variant, "success")  # the reply is out: never repeat, whatever happens next

    try:
        revealed = _extract_hidden(sender.fetch(url), url, sel)
    except BudgetExhausted:
        # the reply is out and recorded; only the read of the revealed page ran into the budget: flag it, never reply again
        _mark_failed(conn, leak, "reply sent; reading the revealed page hit the read budget: check the thread by hand")
        _flag_attention(conn, leak, "reply sent but the reveal read was postponed by the read budget")
        raise
    except (block_detector.BlockedError, RealSiteRefused):
        raise
    except Exception as exc:  # noqa: BLE001
        revealed, exc_name = None, type(exc).__name__
    if revealed is None:
        _mark_failed(conn, leak, "reply sent but the revealed content was not recognised")
        _flag_attention(conn, leak, "reply sent but the revealed content was not recognised")
        return ReplyResult(True, "failed", "reveal not recognised", variant)
    text, links, images = revealed
    _store_reveal(conn, leak, text[:MAX_HIDDEN_CHARS], links[:MAX_HIDDEN_LINKS], images[:MAX_HIDDEN_LINKS])
    return ReplyResult(True, "revealed", "", variant)


def _record(conn, site_id, leak_id, thread_id, variant, status):
    with conn:
        conn.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) "
                     "VALUES (?, ?, ?, 'reply', ?, ?, ?)", (site_id, leak_id, thread_id, variant, _stamp(_now()), status))


def _mark_failed(conn, leak, note):
    with conn:
        conn.execute("UPDATE raw_leaks SET reply_status = 'failed' WHERE source_post_id = ?", (leak["external_id"],))
        conn.execute("UPDATE leaks SET hidden_content_status = 'failed', reply_note = ? WHERE id = ?", (note, leak["id"]))


def _store_reveal(conn, leak, text, links, images):
    """Hidden content goes to the raw hidden_* columns (the only raw columns allowed to change) and into leaks."""
    with conn:
        conn.execute("UPDATE raw_leaks SET reply_status = 'succeeded', hidden_body_text_raw = ?, hidden_links_raw = ? WHERE source_post_id = ?",
                     (text, json.dumps({"links": links, "images": images}), leak["external_id"]))
        known = json.loads(leak["images_json"] or "[]")
        conn.execute("UPDATE leaks SET hidden_content_status = 'revealed', description = ?, images_json = ?, needs_manual_attention = 0, reply_note = NULL "
                     "WHERE id = ?", ((leak["description"] or "") + "\n\n[hidden content]\n" + text, json.dumps(known + [i for i in images if i not in known]),
                                      leak["id"]))
    lost = 0
    for link in agent_db.unique_urls(links):  # quarantined text rows for the LinkAgent; never opened; a duplicate is queued once
        try:
            agent_db.enqueue_link(conn, leak["id"], "hidden", link)
        except Exception:  # noqa: BLE001
            lost += 1
    if lost:  # never lose links silently
        with conn:
            conn.execute("UPDATE leaks SET needs_manual_attention = 1, reply_note = ? WHERE id = ?", (f"{lost} hidden link(s) could not be enqueued", leak["id"]))
    conn.commit()


class HttpReplySender:
    """Production sender: every request goes through fetch_page (guard, block detector); the POST takes its turn in
    send_reply (wait_turn('reply')), hence pace=False here."""

    def __init__(self, session, sel=None, data_dir=None, monitor=None):
        self.session, self.data_dir, self.monitor = session, data_dir, monitor
        self.sel = {**selectors.load(), **(sel or {})}  # a partial selector set (e.g. the mock pair) keeps the form defaults

    def fetch(self, url):
        return fetch.require_ok(fetch.fetch_page(url, session=self.session, data_dir=self.data_dir, monitor=self.monitor, logged_in=True)).html

    ALLOWED_HIDDEN = {"my_post_key", "tid", "action", "subject", "posthash", "quoted_ids", "replyto", "method", "processed", "pid"}
    ALLOWED_QUERY = {"tid", "processed"}

    def _pick_form(self, soup, url, thread_id):
        """Exactly ONE form whose action is the forum's own /newreply.php (same scheme and host as the thread, only known query keys, the
        thread's own tid). A hostile page cannot steer the POST to another path, scheme, host or thread (L6-09 / L2-09)."""
        base = urlparse(url)
        good = []
        for form in soup.select(self.sel["reply_form_css"]):
            action = urlparse(urljoin(url, form.get("action") or url))
            if action.netloc != base.netloc:  # a hostile page cannot redirect the reply to another host
                raise RealSiteRefused("reply form action points to another host")
            if action.scheme != base.scheme:
                raise RealSiteRefused("reply form action changes the scheme")
            if not action.path.endswith("/newreply.php") or action.params:
                continue
            query = parse_qs(action.query, keep_blank_values=True)
            if not set(query) <= self.ALLOWED_QUERY:
                continue
            wanted = re.sub(r"\D", "", str(thread_id or ""))
            if wanted and "tid" in query and query["tid"] != [wanted]:
                continue
            good.append((form, action))
        if len(good) != 1:
            raise ValueError(f"expected exactly one valid reply form, found {len(good)}")
        return good[0]

    def post_reply(self, url, page_html, text, thread_id=None):
        soup = BeautifulSoup(page_html, "html.parser")
        form, action = self._pick_form(soup, url, thread_id)
        fields = {i["name"]: i.get("value", "") for i in form.find_all("input", {"type": "hidden"}) if i.get("name") in self.ALLOWED_HIDDEN}
        if fields.get("action", "do_newreply") != "do_newreply":
            raise ValueError("reply form carries a different action")
        wanted = re.sub(r"\D", "", str(thread_id or ""))
        if wanted and fields.get("tid", wanted) != wanted:
            raise ValueError("reply form is for another thread")
        fields[self.sel["reply_message_field"]] = text
        result = fetch.fetch_page(action.geturl(), kind="reply", method="POST", data=fields, session=self.session,
                                  data_dir=self.data_dir, monitor=self.monitor, logged_in=True, pace=False)
        if result.status >= 400:
            raise RuntimeError(f"reply POST answered HTTP {result.status}")


def run_reply_queue(conn, sender, *, sel=None, data_dir=None, max_replies=None, sleep=time.sleep, rng=random, now=None):
    """Reply to queued leaks in queue order (live first) at the conservative pace of decision 18. Returns a dict of
    counts. Stops (does not fail) at a cap; a BlockedError propagates = full stop."""
    summary = {"revealed": 0, "failed": 0, "refused": 0, "no_hidden_content": 0, "stopped": "queue_empty"}
    consecutive_failures = 0
    for leak_id in reply_filter.reply_queue(conn):
        if max_replies is not None and summary["revealed"] + summary["failed"] >= max_replies:
            summary["stopped"] = "max_replies"
            break
        if config.is_killed("reply"):
            summary["stopped"] = "kill_switch"
            break
        try:
            result = send_reply(conn, leak_id, sender=sender, sel=sel, data_dir=data_dir, now=now, rng=rng)
        except (block_detector.BlockedError, RealSiteRefused, BudgetExhausted):
            raise
        except Exception:  # noqa: BLE001 - defensive: nothing raises through the batch
            summary["failed"] += 1
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                return _stop_after_failures(conn, summary)
            continue
        if result.status == "failed":
            consecutive_failures += 1
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                summary["failed"] += 1
                return _stop_after_failures(conn, summary)
        elif result.status in ("revealed", "no_hidden_content"):
            consecutive_failures = 0
        if result.status == "deferred":
            summary["stopped"] = "cap: " + result.reason
            break
        if result.status in summary:
            summary[result.status] += 1
        if result.sent:
            _pause_if_due(conn, sleep, rng)
    return summary


MAX_CONSECUTIVE_FAILURES = 3


def _stop_after_failures(conn, summary):
    """L5-03: a site that keeps failing the reply is not hammered: the queue stops after 3 failures in a row and tells the owner."""
    summary["stopped"] = "consecutive_failures"
    key = f"reply_queue_stopped:{_now():%Y-%m-%d}"
    if checkpoints.get(conn, key) is None:
        checkpoints.set(conn, key, "1")
        with conn:
            conn.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (NULL, 'script_stopped', 'critical', ?, ?)",
                         (f"reply queue stopped after {MAX_CONSECUTIVE_FAILURES} consecutive failures: check the site and the reply form", _stamp(_now())))
    return summary


def _pause_if_due(conn, sleep, rng):
    """After every 8-12 replies take a random 60-180 s pause (state survives restarts)."""
    since = int(checkpoints.get(conn, "reply_since_pause", 0) or 0) + 1
    after = int(checkpoints.get(conn, "reply_pause_after", 0) or 0) or rng.randint(*config.REPLY_PAUSE_EVERY)
    if since >= after:
        sleep(rng.uniform(*config.REPLY_PAUSE_SECONDS))
        since, after = 0, rng.randint(*config.REPLY_PAUSE_EVERY)
    checkpoints.set(conn, "reply_since_pause", since)
    checkpoints.set(conn, "reply_pause_after", after)
