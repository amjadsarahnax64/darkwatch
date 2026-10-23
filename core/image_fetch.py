"""Images of leaks: download (guarded, capped) and enqueue for the ImageAgent worker (D-040, owner decision 5).

Rules enforced in code BEFORE anything is downloaded or sent anywhere:
  * a REAL leak (thread URL not on loopback) gets at most IMAGE_MAX_PER_LEAK (3) download ATTEMPTS (failures count), and the pilot at most IMAGE_MAX_TOTAL (9) in
    total (persisted counter in request_budget.db; only the owner resets it). Mock / synthetic leaks (loopback) are not capped.
  * every decision is appended to data/image_analysis_log.jsonl: ts, leak_id, image_ref (a hash of the URL, never the URL or bytes),
    route, status, duration. Never image bytes, never OCR text.
  * files are saved under data/images/<sha256>.<ext>, mode 600; the row goes to leak_images with a NEW insert (never an UPDATE).
"""
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from core import agent_db, config, fetch, request_budget, site_guard

TOTAL_KEY = "image_real_total"


def log_path(data_dir=None):
    return (Path(data_dir) if data_dir else config.DATA_DIR) / config.IMAGE_LOG_NAME


def image_ref(url):
    return hashlib.sha256(str(url).encode("utf-8", "replace")).hexdigest()[:16]


def log_event(data_dir, leak_id, ref, route, status, duration=None):
    """Append one JSON line. Failure to log is an error for the caller: the cap meter must not silently miss rows."""
    entry = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "leak_id": str(leak_id), "image_ref": ref, "route": route,
             "status": status, "duration_s": None if duration is None else round(duration, 2)}
    path = log_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)


def read_log(data_dir=None):
    path = log_path(data_dir)
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def is_real_leak(leak_url):
    return not site_guard.is_loopback_host(urlparse(leak_url or "").hostname)


def images_used_total(data_dir=None):
    return request_budget.total_used(data_dir, TOTAL_KEY)


def reset_image_total(data_dir=None):
    """Owner-only maintenance between pilot sessions. REFUSED while the pilot gate is open: the caps must not be resettable during a pilot (D-065)."""
    if site_guard.gate_open(data_dir):
        raise PermissionError("the pilot gate is open: the image caps cannot be reset (close the gate first)")
    request_budget.reset_total(data_dir, TOTAL_KEY)
    request_budget.reset_total_prefix(data_dir, "image_leak:")


def _route():
    """The route the worker will use (audit M2): "vision_allowlist" = the allow-listed models on the vision proxy, "local_only" = no model call (empty allow-list)."""
    return "vision_allowlist" if config.vision_allowlist() else "local_only"


def enqueue_images(conn, leak_id, leak_url, image_urls, *, data_dir=None, found_in="visible", session=None, fetcher=None):
    """Download (within the caps) and enqueue the images of one leak. Returns a dict of counts. A failed image never stops the others.
    `fetcher(url) -> (bytes, ext)` is replaceable for tests; the default is the guarded fetch_image_bytes."""
    data_dir = Path(data_dir) if data_dir else config.DATA_DIR
    real = is_real_leak(leak_url) or any(is_real_leak(u) for u in image_urls)      # an image on a non-loopback host is real whatever the leak URL says (audit M3)
    fetcher = fetcher or (lambda u: fetch.fetch_image_bytes(u, session=session, data_dir=data_dir))
    leak_key = f"image_leak:{leak_id}"  # ATTEMPTS per leak (a failed download counts too), persisted
    result = {"enqueued": 0, "refused_cap": 0, "failed": 0}
    seen = set()
    for url in image_urls:
        ref = image_ref(url)
        if url in seen:
            continue
        seen.add(url)
        if real and request_budget.total_used(data_dir, leak_key) >= config.IMAGE_MAX_PER_LEAK:
            log_event(data_dir, leak_id, ref, _route(), "refused_cap_per_leak")
            result["refused_cap"] += 1
            continue
        if real:
            try:
                request_budget.charge_total(data_dir, TOTAL_KEY, config.IMAGE_MAX_TOTAL)  # counts the ATTEMPT before it is fetched (fail closed)
                request_budget.charge_total(data_dir, leak_key, config.IMAGE_MAX_PER_LEAK)
            except request_budget.PilotCapReached:
                log_event(data_dir, leak_id, ref, _route(), "refused_cap_total_or_leak")
                result["refused_cap"] += 1
                continue
        start = time.monotonic()
        try:
            body, ext = fetcher(url)
            folder = data_dir / "images"
            folder.mkdir(parents=True, exist_ok=True)
            os.chmod(folder, 0o700)
            path = folder / f"{hashlib.sha256(body).hexdigest()}{ext}"
            if not path.exists():
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(body)
            agent_db.enqueue_image(conn, leak_id, found_in, str(path.resolve()))
            log_event(data_dir, leak_id, ref, _route(), "enqueued", time.monotonic() - start)
            result["enqueued"] += 1
        except (fetch.NotAnImage, fetch.HttpStatusError, fetch.SiteRequestError, fetch.ResponseTooLarge, ValueError, OSError) as exc:
            log_event(data_dir, leak_id, ref, _route(), f"download_failed:{type(exc).__name__}", time.monotonic() - start)
            result["failed"] += 1
    return result
