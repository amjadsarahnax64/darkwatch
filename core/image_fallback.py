"""D-062: an image must never be lost silently. When the retry budget of an image is used up (all allow-listed models failed or the proxy stayed down; or the
row was parked), it is finished WITHOUT any model: Tesseract (ara+eng) + the deterministic Palestine cues, by the real image worker in local-only mode
(agent patch 3) on a SCRATCH database. The agent stays the only writer of its columns (in its own scratch DB); the real leak_images row is never touched.
Weak text -> unreadable. If even that is impossible (patch missing, gate closed for a real image, worker error / timeout) the image gets a durable
"not analysed" Needs-attention item (see image_results)."""
import sqlite3
import tempfile
from pathlib import Path

from core import agent_db, agent_runner, config, db, site_guard

NOT_ANALYSED = "unreadable:not_analysed:"


def exhausted(row):
    """True for an image whose retry budget is used up: parked (max_attempts_exceeded) or still retryable after the maximum number of claims."""
    if row["status"] != "failed":
        return False
    if (row["reason"] or "").startswith("max_attempts_exceeded"):
        return True
    return bool(row["retryable"]) and int(row["attempts"] or 0) >= config.IMAGE_MAX_ATTEMPTS


def _pseudo(row, **over):
    out = {k: row[k] for k in row.keys()}
    out.update(over)
    return out


def _not_analysed(row, why):
    return _pseudo(row, status="failed", retryable=0, classification=None, reason=NOT_ANALYSED + why[:150])


def local_finish(conn, rows, *, data_dir=None, timeout=900, run=None):
    """rows = exhausted leak_images rows. Returns {image_id: pseudo row} with the final status of each (a dict that review_image can read)."""
    run = run or agent_runner.run_worker
    data_dir = Path(data_dir) if data_dir else config.DATA_DIR
    out, todo = {}, []
    gate = site_guard.gate_open(data_dir)
    for row in rows:
        if agent_runner.leak_is_real(conn, row["leak_id"]) and not gate:
            out[row["id"]] = _not_analysed(row, "gate_closed_for_real_image")
        else:
            todo.append(row)
    if not todo:
        return out
    if not agent_runner.local_only_installed():
        for row in todo:
            out[row["id"]] = _not_analysed(row, "local_only_mode_not_installed")
        return out
    try:
        with tempfile.TemporaryDirectory(prefix="dw_local_finish_") as tmp:
            scratch = Path(tmp) / "scratch.db"
            db.init_db(scratch)
            sconn = db.connect(scratch)
            sconn.row_factory = sqlite3.Row
            try:
                for row in todo:
                    agent_db.enqueue_image(sconn, row["leak_id"], row["found_in"], row["image_path"])
                run("image", str(scratch), args=("--once",), data_dir=data_dir, timeout=timeout, force_local_only=True)
                for row in todo:
                    r = sconn.execute("SELECT * FROM leak_images WHERE leak_id = ? AND found_in = ? AND image_path = ?", (str(row["leak_id"]), row["found_in"], row["image_path"])).fetchone()
                    if r is None or r["status"] not in ("success", "failed"):
                        out[row["id"]] = _not_analysed(row, "local_only_worker_gave_no_result")
                    elif r["status"] == "success":
                        out[row["id"]] = _pseudo(row, status="success", reason=r["reason"] or "local_only:no_model_used", retryable=0, classification=r["classification"],
                                                 extracted_text=r["extracted_text"], vision_text=r["vision_text"], palestine_signal=r["palestine_signal"])
                    elif (r["reason"] or "").startswith("unreadable:local_only"):
                        out[row["id"]] = _pseudo(row, status="failed", reason=r["reason"], retryable=0, classification=None, extracted_text=r["extracted_text"],
                                                 vision_text=r["vision_text"])
                    else:
                        out[row["id"]] = _not_analysed(row, "local_only_failed:" + (r["reason"] or "")[:80])
            finally:
                sconn.close()
    except Exception as exc:  # noqa: BLE001 - impossible = surface it, never lose the image
        for row in todo:
            out.setdefault(row["id"], _not_analysed(row, "local_only_error:" + type(exc).__name__))
    return out
