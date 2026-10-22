"""Post-worker layer for ImageAgent results (D-059 stage 2). Reads the agent's columns (read only), writes ONLY our tables/columns:
image_review, leaks.needs_manual_attention/reply_note, geo_ambiguous_log, leak_links (through the LinkAgent's insert helper, quarantined text rows).

* union text = the model transcript + the local Tesseract lines the model did not contain (the agent keeps the Tesseract text in `vision_text` on the
  strict primary path); disagreement = 1 - token_set_ratio when both sides have enough text; a big disagreement is flagged.
* watchlist + context signals (.ps / +970 ...) on the UNION; UPGRADE-ONLY: an image can add evidence (attention flag, review log row, a queued reply
  decision for a leak that was archived), it can never lower a label, never un-queue, never mark a leak "not Palestine".
* every URL found in the union text is enqueued to the LinkAgent as a quarantined TEXT row (found_in 'visible'); the origin (image id) and the URL
  hashes are kept in image_review. URLs are never opened.
* an `unreadable` image (agent: status failed, retryable 0, reason "unreadable:...") becomes status unreadable + a Needs-attention item; it is never
  treated as a negative.
"""
import contextlib
import fcntl
import hashlib
import json
import re
from datetime import datetime, timezone

from rapidfuzz import fuzz

from core import agent_db, config, image_fallback, palestine_pipeline, reply_filter, watchlist
from core.normalize import normalize_text

DISAGREE_FLAG = 60          # token_set_ratio below this (both sides >= MIN_COMPARE chars) = flagged
MIN_COMPARE = 40
MAX_URLS_PER_IMAGE = 50
MAX_URL_TEXT = 20000        # the URL scan never looks at more than this (ReDoS / CPU bound)
IMAGE_EVIDENCE_CAN_QUEUE = False   # OWNER DECISION PENDING (audit M3): image text from an untrusted model alone does not queue a reply
URL_RE = re.compile(r"(?i)\b(?:https?://[^\s<>\"'\]\)]+|www\.[^\s<>\"'\]\)]+|[a-z0-9][a-z0-9.-]{0,60}\.(?:onion|i2p|loki)\b[^\s<>\"'\]\)]*|"
                    r"[a-z0-9][a-z0-9-]{0,60}(?:\.[a-z0-9-]{1,60}){0,6}\.(?:com|net|org|io|ps|il|info|me|co|xyz|ru|cc|to|ly|link|site|top|club)(?:/[^\s<>\"'\]\)]*)?)")
TRAIL = ".,;:!?)]}>'\""


def url_ref(url):
    return hashlib.sha256(url.encode("utf-8", "replace")).hexdigest()[:16]


def extract_urls(text):
    """Every URL-looking token in the text, cleaned and de-duplicated, in order. Pure text work: nothing is opened."""
    out, seen = [], set()
    for m in URL_RE.finditer((text or "")[:MAX_URL_TEXT]):
        url = m.group(0).rstrip(TRAIL)
        authority = url.split("://", 1)[-1].split("/", 1)[0]
        if "@" in authority or len(url) < 4 or len(url) > 2000:
            continue
        key = url.lower()
        if key not in seen:
            seen.add(key)
            out.append(url)
    return out[:MAX_URLS_PER_IMAGE]


def union_text(model_text, ocr_text):
    """Model transcript first, then every Tesseract line that the model text does not already contain."""
    model_text, ocr_text = (model_text or "").strip(), (ocr_text or "").strip()
    if not ocr_text or ocr_text == model_text:
        return model_text
    base = normalize_text(model_text)
    extra = []
    for line in ocr_text.splitlines():
        flat = normalize_text(line)
        if len(flat) < 4:
            continue
        if flat in base or (base and fuzz.partial_ratio(flat, base) >= 85):
            continue
        extra.append(line.strip())
    return "\n".join(([model_text] if model_text else []) + extra)


def disagreement(model_text, ocr_text):
    """None when either side is too short to compare, else 0..1 (1 = completely different)."""
    a, b = normalize_text(model_text or ""), normalize_text(ocr_text or "")
    if len(a) < MIN_COMPARE or len(b) < MIN_COMPARE:
        return None
    return round(1 - fuzz.token_set_ratio(a, b) / 100, 3)


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _attention(conn, leak_id, note):
    with conn:
        conn.execute("UPDATE leaks SET needs_manual_attention = 1, reply_note = CASE WHEN reply_note IS NOT NULL AND reply_note != '' "
                     "THEN substr(reply_note || ' | ' || ?, 1, 400) ELSE ? END WHERE id = ?", (note, note, leak_id))   # appends: never overwrites an existing note


def _review_log(conn, leak_id, evidence, conf=None):
    with conn:
        conn.execute("INSERT INTO geo_ambiguous_log (leak_id, created_at, source, palestine_confidence, israel_signal_confidence, evidence) "
                     "VALUES (?, datetime('now'), 'reply_decision', ?, NULL, ?)", (leak_id, conf, evidence[:300]))


def _status_of(row):
    reason = row["reason"] or ""
    if row["status"] == "success":
        return "analysed"
    if reason.startswith("unreadable:") and not row["retryable"]:
        return "unreadable"
    if row["retryable"]:
        return "retryable"
    return "rejected"


def review_image(conn, row, entries):
    """One leak_images row -> one image_review row (+ upgrades). Returns the status. Never raises for content problems."""
    lid = str(row["leak_id"])
    leak = conn.execute("SELECT * FROM leaks WHERE id = ?", (int(lid),)).fetchone() if lid.isascii() and lid.isdigit() and len(lid) <= 18 else None
    status = _status_of(row)
    model_text = (row["extracted_text"] or "") if status != "unreadable" else ""
    ocr_text = row["vision_text"] or (row["extracted_text"] if status == "unreadable" else "") or ""
    text = union_text(model_text, ocr_text) if status != "unreadable" else (ocr_text or "")
    dis = disagreement(model_text, ocr_text) if status == "analysed" else None
    signals = []
    if status == "unreadable":
        signals.append((row["reason"] or "")[:200])
    if dis is not None and dis * 100 > 100 - DISAGREE_FLAG:
        signals.append(f"disagrees_with_tesseract:{dis}")
    if (row["reason"] or "").startswith("local_only:"):
        signals.append("local_only_fallback")             # no model read this image: Tesseract + deterministic cues only (D-062)
    urls = extract_urls(text) if status in ("analysed", "unreadable") else []
    enqueued, refs = 0, []
    if leak is not None:
        existing = {r[0].lower() for r in conn.execute("SELECT url FROM leak_links WHERE leak_id = ?", (str(leak["id"]),))}
        for url in urls:
            refs.append(url_ref(url))
            if url.lower() in existing:
                continue
            try:
                agent_db.enqueue_link(conn, leak["id"], "visible", url)  # a quarantined TEXT row; never opened, never fetched
                enqueued += 1
            except Exception:  # noqa: BLE001 - one bad link never stops the image
                signals.append("link_enqueue_failed")
        if text.strip() and status in ("analysed", "unreadable"):
            _upgrade_from_evidence(conn, leak, text, entries, row["id"])
            if "local_only_fallback" in signals and "palestine_signal" in row.keys() and row["palestine_signal"] == 1 and palestine_pipeline.latest_geo(conn, leak["id"]) != "palestine":
                _attention(conn, leak["id"], f"image {row['id']} (local read, no model) shows Palestinian cues but the leak label is not palestine: review")
        if status == "unreadable" and (row["reason"] or "").startswith(image_fallback.NOT_ANALYSED):
            _attention(conn, leak["id"], f"image {row['id']} NOT ANALYSED ({(row['reason'] or '')[len(image_fallback.NOT_ANALYSED):][:100]}): no model and no local read finished it; look at it by hand; NOT a negative")
        elif status == "unreadable":
            _attention(conn, leak["id"], f"image {row['id']} could not be read reliably ({(row['reason'] or '')[10:120]}): look at it by hand; NOT a negative")
        elif status == "rejected":
            _attention(conn, leak["id"], f"image {row['id']} was rejected by the sanitizer / agent ({(row['reason'] or '')[:80]}): look at it by hand; NOT a negative")
        elif any(s.startswith("disagrees") for s in signals):
            _attention(conn, leak["id"], f"image {row['id']}: model text and Tesseract disagree strongly: look at it by hand")
    with conn:
        conn.execute("INSERT OR REPLACE INTO image_review (image_id, leak_id, status, origin, signals, union_chars, disagreement, url_refs, urls_found, urls_enqueued, "
                     "source_analyzed_at, reviewed_at) VALUES (?, ?, ?, 'visible', ?, ?, ?, ?, ?, ?, ?, ?)",
                     (row["id"], leak["id"] if leak is not None else None, status, json.dumps(signals), len(text), dis, json.dumps(refs), len(urls), enqueued,
                      row["analyzed_at"], _now()))
    return status


def _upgrade_from_evidence(conn, leak, text, entries, image_id):
    """UPGRADE-ONLY: evidence found in the image text can raise attention / queue a reply, never lower anything."""
    match = watchlist.match(text[:20000], entries)
    strong = match.confirmed or match.context.strong_signals
    if not strong:
        return
    label = palestine_pipeline.latest_geo(conn, leak["id"])
    names = ", ".join((match.confirmed or match.context.strong_signals)[:3])
    if label != "palestine":
        _attention(conn, leak["id"], f"image {image_id} holds Palestinian evidence ({names}) but the leak label is {label or 'not analysed'}: review")
        _review_log(conn, leak["id"], f"image union evidence: {names}")
    decision = reply_filter.decide(match, label or "not_applicable", "low")
    if IMAGE_EVIDENCE_CAN_QUEUE and decision.status == reply_filter.QUEUED and leak["hidden_content_status"] == reply_filter.ARCHIVED:
        with conn:  # upgrade an archived leak to queued; the opposite direction never happens here
            conn.execute("UPDATE leaks SET hidden_content_status = ?, reply_layer = ? WHERE id = ? AND hidden_content_status = ?",
                         (decision.status, decision.layer, leak["id"], reply_filter.ARCHIVED))


@contextlib.contextmanager
def _exclusive():
    """One review pass at a time across processes: the 'URL already queued?' check and the insert are not atomic, so two passes would queue a URL twice."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.DATA_DIR / "image_review.lock", "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def process_images(conn, entries=None, limit=500):
    """Review every analysed (or definitively failed) image that has no up-to-date review. Returns counts per status."""
    with _exclusive():
        return _process_images(conn, entries, limit)


def _process_images(conn, entries, limit):
    entries = entries if entries is not None else watchlist.load_entries(conn)
    rows = conn.execute("SELECT i.* FROM leak_images i LEFT JOIN image_review r ON r.image_id = i.id WHERE i.status IN ('success', 'failed') "
                        "AND (r.image_id IS NULL OR COALESCE(r.source_analyzed_at, -1) != COALESCE(i.analyzed_at, -1)) ORDER BY i.id LIMIT ?", (limit,)).fetchall()
    counts = {"analysed": 0, "unreadable": 0, "retryable": 0, "rejected": 0}
    done = {}
    stuck = [r for r in rows if image_fallback.exhausted(r)]
    if stuck:                                           # retry budget used up: finish through the local-only path, or surface it (D-062)
        try:
            done = image_fallback.local_finish(conn, stuck)
        except Exception:  # noqa: BLE001
            done = {r["id"]: image_fallback._not_analysed(r, "local_finish_error") for r in stuck}
    for row in rows:
        row = done.get(row["id"], row)
        try:
            counts[review_image(conn, row, entries)] += 1
        except Exception:  # noqa: BLE001 - one bad row never stops the batch
            continue
    return counts
