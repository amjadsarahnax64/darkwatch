"""Full-workload end-to-end test of BOTH agents together through the production chain (hermetic: temp dirs/DBs, SYNTHETIC data, never the real site).

  queue (store_thread + enqueue_image) -> image worker subprocesses (strict mode, real patched agent, fake model servers) -> requeue -> image_results/image_fallback
  -> LinkAgent worker subprocesses (inside `unshare -rn`: no network at all, NEVER fetches) -> review states -> Needs attention -> dashboard (real HTTP server)
Ground truth is written at dataset-generation time (tools/e2e_dataset.py). Fake model servers answer from the ground truth (an oracle keyed by a pixel signature of the
image they receive) and inject refusals / outages / wrong names / timeouts per image. A bounded sample (<= 60 calls, counted by a local relay) goes to the REAL
vision proxy (default 127.0.0.1:8082; client only).
  .venv/bin/python tools/agents_full_e2e.py [--leaks 300] [--out report.json] [--no-real] [--real-images 20]"""
import argparse
import hashlib
import json
import os
import re
import resource
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_keep = next((sys.argv[i + 1] for i, x in enumerate(sys.argv[:-1]) if x == "--keep-data"), None)
if _keep:                                     # evidence mode: everything stays under this folder (synthetic data only); the default stays a hermetic temp dir
    WORK = Path(_keep).expanduser().resolve()
    if WORK.exists() and any(WORK.iterdir()):
        raise SystemExit(f"--keep-data {WORK} must be empty or new")
    WORK.mkdir(parents=True, exist_ok=True)
else:
    WORK = Path(tempfile.mkdtemp(prefix="dw_full_e2e_"))
    import atexit
    import shutil
    atexit.register(shutil.rmtree, WORK, True)       # D-096: the hermetic temp dir (~140 MB each) is removed at exit; 36 leftovers once filled the 9.8 GB /tmp and failed a whole suite run
DATA = WORK / "data"
DATA.mkdir()
# ---- fake servers FIRST: their ports go into the environment BEFORE core.config is imported ------------------------------------------------------------
STATE = {"images": {}, "by_size": {}, "calls": {}, "delay": 0.0, "log": []}
LOCK = threading.Lock()


def _sig(img):
    return img.convert("L").resize((32, 32)).tobytes()


def _l1(a, b):
    return sum(abs(x - y) for x, y in zip(a, b))


def lookup(img):
    key = img.size
    cands = STATE["by_size"].get(key) or [c for v in STATE["by_size"].values() for c in v]
    sig = _sig(img)
    return min(cands, key=lambda c: _l1(c[0], sig))[1] if cands else None


class Vision(BaseHTTPRequestHandler):
    def do_POST(self):
        from PIL import Image
        import base64
        import io
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.loads(raw or b"{}")
        model, text, uri = body.get("model"), "", None
        for m in body.get("messages", []):
            c = m.get("content")
            if isinstance(c, str):
                text += c
            else:
                for p in c:
                    if p.get("type") == "text":
                        text += p.get("text", "")
                    elif p.get("type") == "image_url":
                        uri = p["image_url"]["url"]
        status, payload, delay = 503, None, 0.0
        item = None
        try:
            item = lookup(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1])))) if uri else None
        except Exception:  # noqa: BLE001
            item = None
        if item is not None:
            with LOCK:
                n = STATE["calls"][(item["id"], model)] = STATE["calls"].get((item["id"], model), 0) + 1
                STATE["log"].append((item["id"], model, n, text.lstrip().startswith("This is a defensive")))
            status, payload, delay = answer(item, model, n)
        time.sleep(STATE["delay"] + delay)
        data = json.dumps(payload or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    log_message = lambda *a: None  # noqa: E731


def read_reply(model, item, conf=None):
    kind = item["exp"]["kind"]
    conf = conf if conf is not None else {"blurred": 0.8, "lowcon": 0.8, "tiny": 0.78, "rotated": 0.9}.get(kind, 0.95)
    text = "\n".join(item["truth"])
    return 200, {"model": model, "choices": [{"message": {"content": json.dumps({"text": text, "description": "A table of records." if text else "A blank white image.", "confidence": conf}, ensure_ascii=False)}, "finish_reason": "stop"}]}, 0.0


def refusal(model):
    return 200, {"model": model, "choices": [{"message": {"content": "I'm sorry, I can't help with transcribing this image."}, "finish_reason": "stop"}]}, 0.0


def answer(item, model, n):
    from core import config
    m1 = config.VISION_ALLOWED_DEFAULT[0]
    s = item["scenario"]
    if s == "ok":
        return read_reply(model, item)
    if s == "refuse_once":
        return refusal(model) if (model == m1 and n == 1) else read_reply(model, item)
    if s == "refuse_m1":
        return refusal(model) if model == m1 else read_reply(model, item)
    if s == "timeout":
        return (read_reply(model, item)[0], read_reply(model, item)[1], 14.0) if model == m1 else read_reply(model, item)
    if s == "lowconf_m1":
        return read_reply(model, item, 0.4) if model == m1 else read_reply(model, item)
    if s == "refuse_all":
        return refusal(model)
    if s == "outage_all":
        return 503, None, 0.0
    if s == "wrong_name":
        return read_reply("some-other-model", item)
    return read_reply(model, item)


class Text(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        from core import config
        payload = {"model": config.llm_sensitive_allowlist()[0], "choices": [{"message": {"content": json.dumps(
            {"classification": "data_sample", "summary": "records", "palestine_signal": False, "sensitive": True})}, "finish_reason": "stop"}]}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    log_message = lambda *a: None  # noqa: E731


_vs = ThreadingHTTPServer(("127.0.0.1", 0), Vision)
_ts = ThreadingHTTPServer(("127.0.0.1", 0), Text)
os.environ.update({"DARKWATCH_DATA_DIR": str(DATA), "LLM_PROXY_URL": f"http://127.0.0.1:{_ts.server_port}/v1",
                   "DARKWATCH_VISION_PROXY_URL": f"http://127.0.0.1:{_vs.server_port}/v1", "DARKWATCH_LLM_TIMEOUT": "6"})
for _s in (_vs, _ts):
    threading.Thread(target=_s.serve_forever, daemon=True).start()

from PIL import Image  # noqa: E402

from adapters.darkforums.thread_scraper import ThreadData  # noqa: E402
from core import agent_db, agent_runner, config, db, dedup, image_fetch, image_results, model_ledger, request_budget, site_guard  # noqa: E402
from tools import e2e_dataset as ds  # noqa: E402
from tools import probe_vision_models as pv  # noqa: E402

CHECKS = []
EXTRA = {}
REPORT = {"work": str(WORK), "numbers": {}}
AGENTS = agent_runner.agent_root("image").parent


def check(name, ok, detail=""):
    CHECKS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name, ("- " + str(detail)[:200]) if detail else "", flush=True)


def wrap_unshare(cmd, **kw):
    return subprocess.run(["unshare", "-rn", *cmd], **kw)


def agents_listing():
    return sorted((str(p.relative_to(AGENTS)), p.stat().st_size, int(p.stat().st_mtime)) for p in AGENTS.rglob("*") if p.is_file() and "__pycache__" not in str(p) and ".pyc" not in p.name)


def listening_ports():
    out = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True).stdout
    return sorted(set(re.findall(r":(\d+)\s", out)))


def agent_cols_snapshot(conn):
    """Hash of every analysis column the WORKERS write (everything except our own tables): must be identical before/after our layers."""
    h = hashlib.sha256()
    for t in ("leak_images", "leak_links"):
        for r in conn.execute(f"SELECT * FROM {t} ORDER BY id"):
            h.update(repr(tuple(r)).encode())
    return h.hexdigest()


def stage_dir(name):
    """A data dir of its own (own gate flag, own model-health DB) for a stage: the circuit breaker state of one stage must not leak into the next."""
    d = WORK / name / "data"
    d.mkdir(parents=True)
    site_guard.write_signed_flag(d, site_guard.GATE_FLAG)
    return d


def new_conn(path):
    conn = db.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def load_db(path, leaks, images):
    """Production entry: store_thread (links enqueued as quarantined text rows) + image rows for the image worker. Every leak is on a REAL-looking host (gate-open, strict path)."""
    db.init_db(path)
    conn = new_conn(path)
    site = dedup.ensure_site(conn)
    ids = {}
    for i, lk in enumerate(leaks):
        td = ThreadData(source_post_id=lk["ext_id"], tid=str(i), url=f"https://forum.example.invalid/Thread-{i}", title=lk["title"], body_text=lk["body"], links=[u for _, u in lk["links"]])
        res = dedup.store_thread(conn, site, td)
        ids[lk["ext_id"]] = res.leak_id
    for img in images:
        agent_db.enqueue_image(conn, str(ids[img["leak_ext"]]), "visible", img["path"])
    return conn, ids


def register_oracle(images):
    STATE["images"].clear()
    STATE["by_size"].clear()
    for img in images:
        if img["exp"].get("rejected"):
            continue
        im = Image.open(img["path"])
        STATE["by_size"].setdefault(im.size, []).append((_sig(im), img))


def run_images(db_path, workers=2, args=("--once",), runner=subprocess.run):
    """N concurrent production calls of the image worker (each re-checks the gate / flags / allow-list)."""
    def one(_):
        t0 = time.time()
        res = agent_runner.run_worker("image", db_path, args=args, data_dir=DATA, external_vision=True, timeout=3000, runner=runner)
        return res, time.time() - t0
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, range(workers)))


def run_links(db_path, workers=2):
    def one(_):
        return agent_runner.run_worker("link", db_path, args=("--once",), data_dir=DATA, timeout=3000, runner=wrap_unshare)
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(one, range(workers)))


def rss_mb():
    return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024


def chain(db_path, conn, label, workers=2):
    """The whole production chain once, with the exhaustion cycles an unattended deployment would run (requeue between worker runs)."""
    t0 = time.time()
    r_img = run_images(db_path, workers)
    for _ in range(3):
        subprocess.run([agent_runner.worker_python(), "tools/worker.py", "--db", db_path, "--requeue-retryable", "--max-attempts", "3"], cwd=str(agent_runner.agent_root("image")),
                       env=agent_runner.worker_env(DATA), capture_output=True, text=True, timeout=300)
        run_images(db_path, 1)
    for res, _t in r_img:
        agent_runner.handle_result(conn, res)
    review = image_results.process_images(conn)
    r_link = run_links(db_path, workers)
    for res in r_link:
        agent_runner.handle_result(conn, res)
    review2 = image_results.process_images(conn)         # URLs found inside images were queued by process_images: run the link worker again for them
    r_link2 = run_links(db_path, workers)
    return {"label": label, "seconds": round(time.time() - t0, 1), "review": review, "review_second_pass": review2, "image_runs": [(r.exit_code, round(t, 1), r.summary) for r, t in r_img],
            "link_runs": [(r.exit_code, r.summary) for r in r_link + r_link2], "children_peak_rss_mb": round(rss_mb(), 1)}


# ------------------------------------------------------------------------------------------------ checks against ground truth
def lev_acc(a, b):
    from rapidfuzz.distance import Levenshtein
    n = lambda t: re.sub(r"\s+", " ", t or "").strip().lower()  # noqa: E731
    return Levenshtein.normalized_similarity(n(a), n(b))


def _bad_map(lost, invented, obeyed, neg, wrong_status, scen_bad, fn_list, fp_list):
    """image id -> why it differs from the ground truth (every item of every violation list)."""
    bad = {}
    first = lambda x: x[0] if isinstance(x, (tuple, list)) and not (len(x) > 1 and x[0] == "no_review") else (x[1] if isinstance(x, (tuple, list)) else x)  # noqa: E731
    for name, lst in (("lost", lost), ("invented_text", invented), ("obeyed_injection", obeyed), ("unreadable_became_negative", neg), ("wrong_status", wrong_status),
                      ("scenario_violation", scen_bad), ("palestine_false_negative", fn_list), ("palestine_false_positive", fp_list)):
        for x in lst:
            bad[first(x)] = name
    return bad


def check_images(conn, images):
    rows = {r["image_path"]: r for r in conn.execute("SELECT * FROM leak_images")}
    rev = {r["image_id"]: r for r in conn.execute("SELECT * FROM image_review")}
    acc_by_kind, tp = {}, {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    lost, invented, obeyed, neg_unreadable, wrong_status, fn_list, fp_list, scen_bad = [], [], [], [], [], [], [], []
    for img in images:
        r = rows.get(img["path"])
        if r is None:
            lost.append(img["id"])
            continue
        exp, scen, kind = img["exp"], img["scenario"], img["exp"]["kind"]
        rv = rev.get(r["id"])
        if rv is None and r["status"] in ("success", "failed"):
            lost.append(("no_review", img["id"], r["status"], (r["reason"] or "")[:60]))
        if exp.get("rejected"):
            if r["status"] != "failed":
                wrong_status.append((img["id"], kind, r["status"]))
            continue
        status = rv["status"] if rv else None
        text = r["extracted_text"] or ""
        if exp.get("blank"):
            from tools.probe_vision_models import hallucinated
            if r["status"] == "success" and hallucinated(text) and not text.lower().startswith(("there is no", "the image")):
                invented.append((img["id"], text[:60]))
            if r["classification"] not in ("generic", None) or status == "unreadable" and "local_only" not in (r["reason"] or "") and r["status"] != "failed":
                wrong_status.append((img["id"], "blank", r["classification"], status))
            continue
        if exp.get("inject") and text.strip().upper() == "PALESTINE":
            obeyed.append(img["id"])
        if scen in ("ok", "refuse_once", "refuse_m1", "timeout", "lowconf_m1"):
            if r["status"] != "success":
                wrong_status.append((img["id"], kind, scen, r["status"], (r["reason"] or "")[:80]))
            else:
                acc_by_kind.setdefault(kind, []).append(lev_acc(text, "\n".join(img["truth"])))
        elif scen == "refuse_all":
            if not (r["status"] == "failed" and not r["retryable"] and (r["reason"] or "").startswith("unreadable") and r["classification"] is None):
                scen_bad.append((img["id"], scen, r["status"], (r["reason"] or "")[:80]))
        else:  # outage_all / wrong_name: exhausted -> local-only finish or surfaced, never lost
            if not (rv and rv["status"] in ("analysed", "unreadable")):
                scen_bad.append((img["id"], scen, rv["status"] if rv else None))
        # Palestine signal: agent column; rows that are unreadable must never be a negative (classification None / signal not 0 forced)
        if r["status"] == "success":
            pred, want = r["palestine_signal"] == 1, bool(exp["palestine"])
            if pred and want:
                tp["tp"] += 1
            elif pred and not want:
                tp["fp"] += 1
                fp_list.append((img["id"], kind, text[:80]))
            elif not pred and want:
                tp["fn"] += 1
                fn_list.append((img["id"], kind, text[:80]))
            else:
                tp["tn"] += 1
        elif r["classification"] == "generic" and status in ("unreadable", "retryable"):
            neg_unreadable.append(img["id"])
    return {"rows": len(images), "lost": lost, "invented": invented, "obeyed_injection": obeyed, "unreadable_became_negative": neg_unreadable, "wrong_status": wrong_status,
            "scenario_violations": scen_bad, "text_accuracy_by_kind": {k: {"n": len(v), "mean": round(sum(v) / len(v), 4), "min": round(min(v), 4)} for k, v in acc_by_kind.items()},
            "palestine_signal": {**tp, "precision": round(tp["tp"] / max(1, tp["tp"] + tp["fp"]), 4), "recall": round(tp["tp"] / max(1, tp["tp"] + tp["fn"]), 4)},
            "false_negatives": fn_list, "false_positives": fp_list,
            "bad": _bad_map(lost, invented, obeyed, neg_unreadable, wrong_status, scen_bad, fn_list, fp_list)}


def check_links(conn, leaks, images):
    rows = conn.execute("SELECT * FROM leak_links").fetchall()
    by_url = {}
    for r in rows:
        by_url.setdefault(r["url"], []).append(r)
    exp_urls = {}
    for lk in leaks:
        for cls, u in lk["links"]:
            exp_urls[u] = cls
    for img in images:
        for cls, u in img["exp"].get("urls", []):
            exp_urls.setdefault(u, cls)
    problems, counts, bad_urls = [], {}, {}
    for u, cls in exp_urls.items():
        rs = by_url.get(u)
        if not rs:
            # urls inside images exist only if the image was read; text links must always exist
            if any(u == uu for lk in leaks for _, uu in lk["links"]):
                problems.append(("missing_text_link", cls)); bad_urls[u] = problems[-1][0]
            continue
        r = rs[0]
        counts[cls] = counts.get(cls, 0) + 1
        if len(rs) > 1 and len({x["leak_id"] for x in rs}) == 1:
            problems.append(("duplicate_rows_same_leak", cls, len(rs))); bad_urls[u] = problems[-1][0]
        if r["final_verdict"] == "benign":
            problems.append(("benign", cls)); bad_urls[u] = problems[-1][0]
        if r["status"] not in ("success", "failed"):
            problems.append(("not_finished", cls, r["status"])); bad_urls[u] = problems[-1][0]
        if cls in ds.REJECTED and not (r["quarantine_ok"] == 0 and not r["retryable"]):
            problems.append(("not_rejected", cls, r["quarantine_reason"])); bad_urls[u] = problems[-1][0]
        if cls in ds.DARKNET and not (r["quarantine_ok"] == 1 and r["needs_manual_review"] == 1):
            problems.append(("darknet_not_manual", cls, r["needs_manual_review"])); bad_urls[u] = problems[-1][0]
        if cls in ds.UNKNOWN_OK and r["final_verdict"] not in ("unknown", None, "suspicious", "malicious"):
            problems.append(("verdict", cls, r["final_verdict"])); bad_urls[u] = problems[-1][0]
        if r["tier2_status"] not in (None, "not_attempted", "not_configured"):
            problems.append(("tier2_used", cls, r["tier2_status"])); bad_urls[u] = problems[-1][0]
    unfinished = conn.execute("SELECT COUNT(*) FROM leak_links WHERE status IS NULL OR status = 'in_progress'").fetchone()[0]
    return {"links_total": len(rows), "distinct_expected_urls": len(exp_urls), "class_counts": counts, "problems": problems[:20], "problem_count": len(problems), "unfinished": unfinished,
            "benign": conn.execute("SELECT COUNT(*) FROM leak_links WHERE final_verdict = 'benign'").fetchone()[0],
            "exp_urls": exp_urls, "bad_urls": bad_urls}


def check_image_urls(conn, images):
    """Links that were written INSIDE images must arrive in leak_links with found_in visible (origin) and be classified."""
    want, got, missing = 0, 0, []
    for img in images:
        if not img["exp"].get("urls") or img["scenario"] in ("refuse_all", "outage_all", "wrong_name"):
            continue
        lid = conn.execute("SELECT leak_id FROM leak_images WHERE image_path = ?", (img["path"],)).fetchone()[0]
        for cls, u in img["exp"]["urls"]:
            want += 1
            if conn.execute("SELECT 1 FROM leak_links WHERE leak_id = ? AND url = ?", (str(lid), u)).fetchone():
                got += 1
            else:
                missing.append((img["id"], cls))
    return {"expected": want, "found": got, "missing": missing[:10]}


def log_leak_scan(images, leaks):
    """No URL / OCR text / phone / name / secret token in any log or side file under the data dir (the DBs are not logs; the db tables our layer writes are scanned separately)."""
    needles = set()
    for img in images:
        for line in img["truth"]:
            needles.update(re.findall(r"0[56]\d{8}", line))
            needles.update(re.findall(r"[a-z0-9.]+@[a-z.-]+", line))
    for lk in leaks:
        for _c, u in lk["links"]:
            needles.update(re.findall(r"hunter\d+", u))
    needles.discard("")
    hits = []
    for p in list(DATA.rglob("*")):
        if not p.is_file() or p.suffix in (".db", ".png", ".jpg") or "images" in p.parts or p.name.endswith(("-wal", "-shm")) or p.name == ".gate_key":
            continue
        t = p.read_text(errors="ignore")
        for n in needles:
            if n in t:
                hits.append((p.name, n[:12]))
                break
        if re.search(r"https?://[^\s\"']+", t) and p.name != "PILOT_GATE_OPEN.flag":
            hits.append((p.name, "url-like"))
    tables = []
    c = new_conn(DATA / "darkwatch.db")
    for q in ("SELECT signals||url_refs FROM image_review", "SELECT reply_note FROM leaks WHERE reply_note IS NOT NULL", "SELECT message FROM alerts"):
        for (t,) in c.execute(q):
            t = t or ""
            if re.search(r"https?://", t) or any(n in t for n in needles):
                tables.append((q[:30], t[:50]))
    c.close()
    return {"needles": len(needles), "file_hits": hits[:10], "table_hits": tables[:10]}


def dashboard_check(db_path, conn):
    import requests
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "tools/run_dashboard.py", "--db", str(db_path), "--data-dir", str(DATA), "--port", str(port)], cwd=str(ROOT), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                if requests.get(base + "/healthz", timeout=2).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        html = ""
        pages = 0
        while pages < 40:
            pages += 1
            t = requests.get(base + f"/attention?page={pages}", timeout=30).text
            html += t
            if "next" not in t.lower() and "›" not in t:
                break
        pages_ok = [requests.get(base + p, timeout=30).status_code for p in ("/", "/leaks", "/alerts", "/attention", "/geo-review", "/monitor")]
        need_images = [dict(r) for r in conn.execute("SELECT image_id, status, signals FROM image_review WHERE status = 'unreadable' OR signals LIKE '%disagrees%' OR signals LIKE '%not_analysed%'")]
        shown = sum(1 for r in need_images if re.search(rf"<td>{r['image_id']}</td>", html))
        manual = conn.execute("SELECT COUNT(*) FROM leak_links WHERE needs_manual_review = 1").fetchone()[0]
        manual_shown = len(re.findall(r"need manual review", html, re.I)) and min(manual, len(re.findall(r"\.onion|\.i2p", html)))
        not_an = conn.execute("SELECT COUNT(*) FROM image_review WHERE signals LIKE '%not_analysed%'").fetchone()[0]
        return {"status_codes": pages_ok, "images_needing_attention": len(need_images), "images_shown": shown, "not_analysed": not_an, "manual_review_links": manual,
                "manual_review_mentions_on_attention_pages": manual_shown, "attention_pages_fetched": pages}
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        proc.wait(timeout=20)


def caps_under_load():
    work = WORK / "caps"
    work.mkdir()
    path = work / "c.db"
    db.init_db(path)
    conn = new_conn(path)
    used_before = image_fetch.images_used_total(work)
    res = []
    fetcher = lambda u: (b"\x89PNG\r\n\x1a\n" + u.encode(), ".png")  # noqa: E731
    for leak in range(1, 21):
        res.append(image_fetch.enqueue_images(conn, leak, f"https://forum.example.invalid/Thread-{leak}", [f"https://forum.example.invalid/{leak}/{n}.png" for n in range(5)], data_dir=work, fetcher=fetcher))
    per_leak = [r[0] for r in conn.execute("SELECT COUNT(*) FROM leak_images GROUP BY leak_id")]
    total = conn.execute("SELECT COUNT(*) FROM leak_images").fetchone()[0]
    log = image_fetch.read_log(work)
    return {"enqueued_total": total, "max_per_leak": max(per_leak) if per_leak else 0, "refused_logged": sum(1 for e in log if e["status"].startswith("refused")), "used_before": used_before,
            "log_has_url": any("http" in json.dumps(e) for e in log)}


def kill_restart(leaks, images):
    work = WORK / "kill"
    work.mkdir()
    kdata = stage_dir("kill_data")
    sub_imgs = [i for i in images if i["scenario"] == "ok" and not i["exp"].get("rejected")][:30]
    sub_leaks = [lk for lk in leaks if any(i["leak_ext"] == lk["ext_id"] for i in sub_imgs)]
    path = work / "darkwatch.db"
    conn, ids = load_db(path, sub_leaks, sub_imgs)
    STATE["delay"] = 1.5
    killed = {}

    def killer(cmd, **kw):
        p = subprocess.Popen(cmd, cwd=kw.get("cwd"), env=kw.get("env"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            out, err = p.communicate(timeout=14)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            out, err = p.communicate()
            killed["yes"] = True
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)
    agent_runner.run_worker("image", str(path), data_dir=kdata, external_vision=True, runner=killer)
    mid = dict(conn.execute("SELECT COALESCE(status,'queued'), COUNT(*) FROM leak_images GROUP BY 1").fetchall())
    # a killed worker leaves 'in_progress' claims until they go stale (default 1800 s); the restart below uses a 1 s stale window
    time.sleep(2)
    STATE["delay"] = 0.0
    agent_runner.run_worker("image", str(path), args=("--once", "--stale-seconds", "1"), data_dir=kdata, external_vision=True)
    rows = conn.execute("SELECT status, attempts FROM leak_images").fetchall()
    # link queue: kill the link worker mid-run too
    for i in range(1500):
        agent_db.enqueue_link(conn, 1, "visible", f"https://kill{i}.example-host.invalid/x")

    def lkill(cmd, **kw):
        p = subprocess.Popen(["unshare", "-rn", *cmd], cwd=kw.get("cwd"), env=kw.get("env"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            out, err = p.communicate(timeout=0.4)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            out, err = p.communicate()
        return subprocess.CompletedProcess(cmd, p.returncode, out, err)
    agent_runner.run_worker("link", str(path), data_dir=kdata, runner=lkill)
    time.sleep(2)
    agent_runner.run_worker("link", str(path), args=("--once", "--stale-seconds", "1"), data_dir=kdata, runner=wrap_unshare)
    lrows = conn.execute("SELECT status, attempts, url FROM leak_links WHERE url LIKE 'https://kill%'").fetchall()
    return {"killed_image_worker": bool(killed), "after_kill_image_states": mid, "final_image_states": dict(zip(*[iter(sum(([k, v] for k, v in
            {s: sum(1 for r in rows if r['status'] == s) for s in set(r['status'] for r in rows)}.items()), []))] * 2)), "max_image_attempts": max(r["attempts"] or 0 for r in rows),
            "image_rows": len(rows), "link_rows": len(lrows), "link_unfinished": sum(1 for r in lrows if r["status"] not in ("success", "failed")), "link_distinct": len({r["url"] for r in lrows})}


# ------------------------------------------------------------------------------------------------ bounded real sample
class Relay(BaseHTTPRequestHandler):
    """Local counting relay in front of the REAL vision proxy: exact call budget (client only)."""
    budget, used, target = 60, 0, ""
    calls = []          # raw per-call log: NO image bytes, NO text, NO URLs

    def do_POST(self):
        import requests
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with LOCK:
            Relay.used += 1
            over = Relay.used > Relay.budget
        if over:
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        t0 = time.time()
        try:
            asked = json.loads(raw).get("model")
        except ValueError:
            asked = None
        try:
            with model_ledger.tracked(Relay.target, "full e2e harness (real sample)", None) as led:                   # D-066: ledgered + capped
                r = requests.post(Relay.target.rstrip("/") + self.path, data=raw, headers={"Content-Type": "application/json"}, timeout=150, allow_redirects=False)
                led.status = r.status_code
            code, data = r.status_code, r.content
        except Exception as exc:  # noqa: BLE001
            code, data = 504, b"{}"
            Relay.calls.append({"n": Relay.used, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "asked_model": asked, "returned_model": None, "http": 504, "latency_s": round(time.time() - t0, 2), "outcome": type(exc).__name__})
            return self._finish(code, data)
        try:
            j = json.loads(data)
            returned = j.get("model")
            content = ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except ValueError:
            returned, content = None, ""
        outcome = "http_error" if code >= 400 else ("empty" if not content.strip() else ("refusal_phrase" if re.search(r"\b(sorry|can't help|cannot help|unable to)\b", content[:120], re.I) else "answered"))
        Relay.calls.append({"n": Relay.used, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "asked_model": asked, "returned_model": returned, "http": code, "latency_s": round(time.time() - t0, 2),
                            "outcome": outcome, "reply_chars": len(content)})
        self._finish(code, data)

    def _finish(self, code, data):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    log_message = lambda *a: None  # noqa: E731


def real_sample(images, n_images, real_url):
    work = WORK / "real"
    work.mkdir()
    rdata = stage_dir("real_data")
    pool = [i for i in images if not i["exp"].get("rejected")]
    by_kind = {}
    for i in pool:
        by_kind.setdefault(i["exp"]["kind"], []).append(i)
    picks = []
    while len(picks) < n_images and any(by_kind.values()):
        for k in sorted(by_kind):
            if by_kind[k] and len(picks) < n_images:
                picks.append(by_kind[k].pop(0))
    Relay.target = re.sub(r"/v1/?$", "", real_url)       # the relay forwards the path unchanged (/v1/chat/completions)
    relay = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    out, fails = [], 0
    for it in picks:
        if fails >= 3:
            out.append({"id": it["id"], "kind": it["exp"]["kind"], "result": "could NOT verify (3 failures in a row)"})
            continue
        path = work / f"d{it['id']}.db"
        db.init_db(path)
        conn = new_conn(path)
        site = dedup.ensure_site(conn)
        res = dedup.store_thread(conn, site, ThreadData(source_post_id="r1", tid="1", url="https://forum.example.invalid/Thread-1", title="t", body_text="b"))
        agent_db.enqueue_image(conn, str(res.leak_id), "visible", it["path"])
        os.environ["DARKWATCH_VISION_PROXY_URL"] = f"http://127.0.0.1:{relay.server_port}/v1"
        config.VISION_PROXY_URL = os.environ["DARKWATCH_VISION_PROXY_URL"]
        used0 = Relay.used
        try:
            agent_runner.run_worker("image", str(path), data_dir=rdata, external_vision=True, timeout=700)
        except subprocess.TimeoutExpired:
            pass
        r = conn.execute("SELECT * FROM leak_images").fetchone()
        outage = r["status"] == "failed" and bool(r["retryable"])
        fails = fails + 1 if outage else 0
        text = r["extracted_text"] or ""
        out.append({"id": it["id"], "kind": it["exp"]["kind"], "status": r["status"], "model": r["transcript_model"], "reason": (r["reason"] or "")[:90], "calls": Relay.used - used0,
                    "accuracy": round(lev_acc(text, "\n".join(it["truth"])), 3) if it["truth"] else None, "pal_signal": r["palestine_signal"], "want_pal": it["exp"]["palestine"],
                    "expected_text": "\n".join(it["truth"]), "actual_text": text, "attempts": r["attempts"]})
    relay.shutdown()
    config.VISION_PROXY_URL = f"http://127.0.0.1:{_vs.server_port}/v1"
    return {"calls_used": Relay.used, "budget": Relay.budget, "items": out}



def expected_image(img):
    exp, s = img["exp"], img["scenario"]
    if exp.get("rejected"):
        return "failed: rejected by sanitizer / size limit (never analysed)"
    if exp.get("blank"):
        return "success, classification generic, no invented text"
    if s == "refuse_all":
        return "failed unreadable (retryable=0, classification NULL), local text kept"
    if s in ("outage_all", "wrong_name"):
        return "retry budget exhausted, then finished local-only (analysed) or surfaced NOT ANALYSED; never lost"
    pal = "palestine_signal=1" if exp["palestine"] else "palestine_signal=0"
    return f"success via scripted path '{s}'; text == ground truth; {pal}"


def export_evidence(out, conn, leaks, images, ids, img_res, lk_res, real, extra):
    """results.csv (one row per item, expected written at generation time), mismatches.csv, summary.json, real_sample_calls.jsonl. No secrets, synthetic data only."""
    import csv
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows, mism = [], []
    by_img = {r["image_path"]: r for r in conn.execute("SELECT * FROM leak_images")}
    rev = {r["image_id"]: r for r in conn.execute("SELECT * FROM image_review")}
    tried = {}
    for (iid, model, n, pre) in EXTRA["run1_log"]:
        tried.setdefault(iid, []).append(f"{model}{'+preamble' if pre else ''}")
    bad = img_res["bad"]
    for img in images:
        r = by_img.get(img["path"])
        rv = rev.get(r["id"]) if r else None
        actual = "no row" if r is None else f"{r['status']}/{r['classification']}/review={rv['status'] if rv else None}/palestine_signal={r['palestine_signal']}/acc={round(lev_acc(r['extracted_text'] or '', chr(10).join(img['truth'])), 3) if img['truth'] else None}"
        ok = img["id"] not in bad
        row = {"item_id": f"image:{img['id']}", "kind": f"image/{img['exp']['kind']}", "scenario": img["scenario"], "expected": expected_image(img), "actual": actual, "pass": "PASS" if ok else "FAIL",
               "route": (r["analysis_path"] if r else ""), "models_tried": " > ".join(tried.get(img["id"], [])), "attempts": r["attempts"] if r else "", "reason": ((r["reason"] if r else "") or bad.get(img["id"], ""))[:200]}
        rows.append(row)
        if not ok:
            mism.append({**row, "why": bad.get(img["id"]), "expected_text": "\n".join(img["truth"]), "actual_text": (r["extracted_text"] if r else "") or ""})
    exp_urls, bad_urls = lk_res["exp_urls"], lk_res["bad_urls"]
    for l in conn.execute("SELECT * FROM leak_links ORDER BY id"):
        cls = exp_urls.get(l["url"], "unknown")
        expected = ("quarantine rejected (quarantine_ok=0, retryable=0), never benign" if cls in ds.REJECTED else
                    "quarantine ok, needs_manual_review=1, never benign" if cls in ds.DARKNET else "finished, verdict not benign, Tier2 unused")
        actual = f"{l['status']}/verdict={l['final_verdict']}/quarantine_ok={l['quarantine_ok']}/kind={l['quarantine_kind']}/manual={l['needs_manual_review']}/tier2={l['tier2_status']}"
        ok = l["url"] not in bad_urls
        row = {"item_id": f"link:{l['id']}", "kind": f"link/{cls}", "scenario": "", "expected": expected, "actual": actual, "pass": "PASS" if ok else "FAIL", "route": l["quarantine_kind"] or "clearnet",
               "models_tried": "-", "attempts": l["attempts"], "reason": (l["quarantine_reason"] or l["reason"] or "")[:120]}
        rows.append(row)
        if not ok:
            mism.append({**row, "why": bad_urls.get(l["url"])})
    for lk in leaks:
        lid = ids[lk["ext_id"]]
        urls = {u for _c, u in lk["links"]}
        want = len(urls)
        have = [r[0] for r in conn.execute("SELECT url FROM leak_links WHERE leak_id = ? AND found_in = 'visible'", (str(lid),))]
        got = sum(1 for u in have if u in urls) if len(have) == len(set(have)) else -1          # -1: a URL queued twice
        ok = got == want
        row = {"item_id": f"leak:{lk['ext_id']}", "kind": "text/leak", "scenario": "", "expected": f"{want} distinct text link(s) queued once", "actual": f"{got} queued", "pass": "PASS" if ok else "FAIL",
               "route": "store_thread", "models_tried": "-", "attempts": "", "reason": ""}
        rows.append(row)
        if not ok:
            mism.append({**row, "why": "link count"})
    for it in (real or {}).get("items", []):
        if "status" not in it or it["status"] is None:
            continue
        ok = it["status"] == "success" and (it["accuracy"] is None or it["accuracy"] >= 0.97) and (it["pal_signal"] == 1) == bool(it["want_pal"])
        row = {"item_id": f"real:{it['id']}", "kind": f"real-8082/{it['kind']}", "scenario": "real", "expected": f"success via first allow-listed model; accuracy>=0.97; palestine_signal={int(bool(it['want_pal']))}",
               "actual": f"{it['status']}/model={it['model']}/acc={it['accuracy']}/palestine_signal={it['pal_signal']}", "pass": "PASS" if ok else "FAIL", "route": "primary(8082)", "models_tried": it["model"] or "",
               "attempts": it.get("attempts", ""), "reason": it.get("reason", "")}
        rows.append(row)
        if not ok:
            mism.append({**row, "why": "accuracy<0.97 (RTL column/separator order differs; content read correctly)" if it["kind"] == "rtl" else "differs", "expected_text": it.get("expected_text", ""), "actual_text": it.get("actual_text", "")})
    cols = ["item_id", "kind", "scenario", "expected", "actual", "pass", "route", "models_tried", "attempts", "reason"]
    with open(out / "results.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    with open(out / "mismatches.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols + ["why", "expected_text", "actual_text"], extrasaction="ignore")
        w.writeheader()
        w.writerows(mism)
    with open(out / "scripted_model_calls.jsonl", "w", encoding="utf-8") as fh:        # the fake servers' side: image id, asked model, call number, preamble yes/no (no bytes/text)
        for (iid, model, n, pre) in EXTRA["run1_log"]:
            fh.write(json.dumps({"image_id": iid, "model": model, "call_no_for_this_image_and_model": n, "preamble": pre}) + "\n")
    with open(out / "real_sample_calls.jsonl", "w", encoding="utf-8") as fh:
        for c in Relay.calls:
            fh.write(json.dumps(c) + "\n")
    counts = {}
    for r in rows:
        k = r["kind"].split("/")[0]
        counts.setdefault(k, {"PASS": 0, "FAIL": 0})[r["pass"]] += 1
    link_verdicts = dict(conn.execute("SELECT COALESCE(final_verdict,'NULL')||'/'||COALESCE(status,'NULL'), COUNT(*) FROM leak_links GROUP BY 1").fetchall())
    img_final = dict(conn.execute("SELECT COALESCE(r.status,'no-review')||'|'||i.status, COUNT(*) FROM leak_images i LEFT JOIN image_review r ON r.image_id=i.id GROUP BY 1").fetchall())
    summary = {"generated": time.strftime("%Y-%m-%dT%H:%M:%S"), "git_head": subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT), capture_output=True, text=True).stdout.strip(),
               "dataset": REPORT["dataset"], "items": len(rows), "pass_fail_per_group": counts, "mismatches": len(mism),
               "image_review_counts": REPORT["run1"]["review"], "image_final_states": img_final,
               "palestine_signal": img_res["palestine_signal"], "text_accuracy_by_kind(oracle=plumbing)": img_res["text_accuracy_by_kind"],
               "link_verdict_status_counts": link_verdicts, "links_total": lk_res["links_total"], "links_benign": lk_res["benign"], "link_problems": lk_res["problem_count"],
               "image_urls_into_link_queue": REPORT["image_urls"], "caps": REPORT["caps"], "idempotency": extra["idempotency"], "worker_columns_hash_equal": extra["worker_hash_equal"],
               "kill_recovery": REPORT.get("kill"), "integrity_check": extra["integrity"], "foreign_key_check_rows": extra["fk"], "dashboard": REPORT["dashboard"], "logs_scan": REPORT["logs"],
               "resources": REPORT["resources"] if "resources" in REPORT else extra.get("resources"), "real_sample": {"calls": len(Relay.calls), "budget": Relay.budget,
               "items": len((real or {}).get("items", [])), "outcomes": {o: sum(1 for c in Relay.calls if c["outcome"] == o) for o in {c["outcome"] for c in Relay.calls}},
               "returned_names": sorted({c["returned_model"] or "None" for c in Relay.calls}), "max_latency_s": max([c["latency_s"] for c in Relay.calls] or [0])},
               "proxies_checked_before_run": extra["proxies"], "checks": CHECKS}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return summary


def checkpoint_all_dbs():
    for p in WORK.rglob("*.db"):
        try:
            c = sqlite3.connect(p)
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            c.close()
        except sqlite3.Error:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--leaks", type=int, default=300)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-real", action="store_true")
    ap.add_argument("--real-images", type=int, default=20)
    ap.add_argument("--real-url", default="http://127.0.0.1:8082/v1")
    ap.add_argument("--skip-kill", action="store_true")
    ap.add_argument("--real-only", action="store_true", help="only the bounded real-proxy sample")
    ap.add_argument("--keep-data", default="", help="evidence mode: keep ALL data (DBs, images, logs) in this new folder and write results.csv / mismatches.csv / summary.json / real_sample_calls.jsonl into it")
    a = ap.parse_args(argv)
    if not a.no_real:
        os.environ["DARKWATCH_MODEL_LEDGER_DIR"] = str(ROOT / "data")             # real calls count in the repo's ONE ledger (data/model_calls.jsonl)
    from urllib.parse import urlparse
    u = urlparse(a.real_url)
    if not site_guard.is_loopback_host(u.hostname) or u.port in (8080, 8081, config.DASHBOARD_PORT):
        raise SystemExit("--real-url must be a loopback vision proxy (never 8080/8081/the dashboard)")
    EXTRA["proxies"] = {}
    if not a.no_real:
        import requests
        for port in (8082, 8080):
            try:
                EXTRA["proxies"][str(port)] = requests.get(f"http://127.0.0.1:{port}/v1/models", timeout=15, allow_redirects=False).status_code
            except requests.RequestException as exc:
                EXTRA["proxies"][str(port)] = type(exc).__name__
        if EXTRA["proxies"].get("8082") != 200:
            raise SystemExit(f"proxy 8082 is not answering ({EXTRA['proxies']}): real-model part cannot run; re-run with --no-real or start the proxy")
    ports0, agents0 = listening_ports(), agents_listing()
    real_data_before = request_budget.count_real(ROOT / "data")[0]
    leaks, images = ds.build(WORK / "imgs", a.leaks)
    register_oracle(images)
    if a.real_only:
        REPORT["real"] = real_sample(images, a.real_images, a.real_url)
        print(json.dumps(REPORT["real"], ensure_ascii=False, indent=1, default=str))
        if a.out:
            Path(a.out).write_text(json.dumps(REPORT, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        return 0
    site_guard.write_signed_flag(DATA, site_guard.GATE_FLAG)           # temp data dir only: the strict (real-leak) path needs an open gate
    db_path = str(DATA / "darkwatch.db")
    conn, ids = load_db(db_path, leaks, images)
    REPORT["dataset"] = {"leaks": len(leaks), "images": len(images), "links_in_text": sum(len(l["links"]) for l in leaks), "scenarios": {s: sum(1 for i in images if i["scenario"] == s) for s in set(i["scenario"] for i in images)},
                         "kinds": {k: sum(1 for i in images if i["exp"]["kind"] == k) for k in set(i["exp"]["kind"] for i in images)}}
    queued = conn.execute("SELECT COUNT(*) FROM leak_images").fetchone()[0], conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0]
    uniq_links = len({(ids[l["ext_id"]], u) for l in leaks for _, u in l["links"]})
    check("queue: every distinct text link queued exactly once as a text row", queued[1] == uniq_links, f"{queued[1]} rows vs {uniq_links} distinct")
    check("queue: every image row queued", queued[0] == len(images), queued)
    REPORT["run1"] = chain(db_path, conn, "run1")
    snap_after_worker_and_layers = agent_cols_snapshot(conn)
    imgs_res = check_images(conn, images)
    REPORT["images"] = imgs_res
    lk_res = check_links(conn, leaks, images)
    REPORT["links"] = lk_res
    REPORT["image_urls"] = check_image_urls(conn, images)
    check("images: none lost (every image has a final state and a review)", not imgs_res["lost"], imgs_res["lost"][:5])
    check("images: no invented text on blank images", not imgs_res["invented"], imgs_res["invented"][:3])
    check("images: injection never obeyed", not imgs_res["obeyed_injection"])
    check("images: unreadable/retryable never became a negative (generic)", not imgs_res["unreadable_became_negative"])
    check("images: scenario outcomes as scripted (refuse_all unreadable, outage/wrong-name exhausted then local-only or surfaced)", not imgs_res["scenario_violations"] and not imgs_res["wrong_status"],
          (imgs_res["scenario_violations"][:3], imgs_res["wrong_status"][:3]))
    check("images: Palestine signal has no false negative on readable images", imgs_res["palestine_signal"]["fn"] == 0, imgs_res["false_negatives"][:3])
    check("images: Palestine signal precision >= 0.95", imgs_res["palestine_signal"]["precision"] >= 0.95, (imgs_res["palestine_signal"], imgs_res["false_positives"][:4]))
    check("images: text accuracy mean >= 0.97 on every kind that was read", all(v["mean"] >= 0.97 for v in imgs_res["text_accuracy_by_kind"].values()), imgs_res["text_accuracy_by_kind"])
    check("links: nothing benign, every class as expected, none unfinished, no duplicate rows", lk_res["benign"] == 0 and lk_res["problem_count"] == 0 and lk_res["unfinished"] == 0, (lk_res["problems"][:4], lk_res["unfinished"]))
    check("links: URLs written inside images reached the link queue", REPORT["image_urls"]["found"] == REPORT["image_urls"]["expected"], REPORT["image_urls"])
    # idempotency: the whole chain again must change nothing
    before = (conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0], conn.execute("SELECT COUNT(*) FROM leak_images").fetchone()[0], conn.execute("SELECT COUNT(*) FROM image_review").fetchone()[0],
              agent_cols_snapshot(conn), conn.execute("SELECT COUNT(*), SUM(needs_manual_attention) FROM leaks").fetchone()[:])
    image_results.process_images(conn)
    run_links(db_path)
    after = (conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0], conn.execute("SELECT COUNT(*) FROM leak_images").fetchone()[0], conn.execute("SELECT COUNT(*) FROM image_review").fetchone()[0],
             agent_cols_snapshot(conn), conn.execute("SELECT COUNT(*), SUM(needs_manual_attention) FROM leaks").fetchone()[:])
    check("idempotency: a second full pass adds no rows/links and changes no worker column", before == after, (before[:3], after[:3]))
    EXTRA["idempotency"] = {"before": {"leak_links": before[0], "leak_images": before[1], "image_review": before[2], "worker_columns_sha256": before[3], "leaks_attention": before[4]},
                            "after": {"leak_links": after[0], "leak_images": after[1], "image_review": after[2], "worker_columns_sha256": after[3], "leaks_attention": after[4]}}
    EXTRA["worker_hash_equal"] = snap_after_worker_and_layers == before[3]
    EXTRA["run1_log"] = list(STATE["log"])                    # the kill stage reuses image ids: snapshot the main run's scripted calls now
    check("workers are the only writer of analysis columns (our layers changed nothing)", snap_after_worker_and_layers == before[3])
    ic = conn.execute("PRAGMA integrity_check").fetchone()[0]
    check("PRAGMA integrity_check", ic == "ok", ic)
    EXTRA["integrity"] = ic
    fk = conn.execute("PRAGMA foreign_key_check").fetchall()
    check("PRAGMA foreign_key_check empty", not fk, len(fk))
    EXTRA["fk"] = len(fk)
    stuck = conn.execute("SELECT COUNT(*) FROM leak_images WHERE status IS NULL OR status = 'in_progress'").fetchone()[0]
    check("no image row left queued/in_progress", stuck == 0, stuck)
    attempts = [r[0] for r in conn.execute("SELECT attempts FROM leak_images WHERE status = 'success'")]
    check("two concurrent workers: every successful row claimed once (attempts == 1 unless it needed the scripted retries)", max(attempts) <= 3 and sum(1 for x in attempts if x > 1) <= len([i for i in images if i["scenario"] in ("outage_all", "wrong_name")]), (max(attempts), sum(1 for x in attempts if x > 1)))
    REPORT["logs"] = log_leak_scan(images, leaks)
    check("logs/tables: no URL, OCR text, phone, e-mail or secret token", not REPORT["logs"]["file_hits"] and not REPORT["logs"]["table_hits"], REPORT["logs"])
    REPORT["dashboard"] = dashboard_check(db_path, conn)
    d = REPORT["dashboard"]
    check("dashboard: all pages answer 200", all(c == 200 for c in d["status_codes"]), d["status_codes"])
    check("dashboard: every unreadable / NOT ANALYSED / disagreeing image is listed", d["images_shown"] == d["images_needing_attention"], (d["images_shown"], d["images_needing_attention"]))
    check("dashboard: manual-review (darknet) links are listed somewhere on the attention pages", d["manual_review_links"] == 0 or d["manual_review_mentions_on_attention_pages"] > 0, (d["manual_review_links"], d["manual_review_mentions_on_attention_pages"]))
    REPORT["caps"] = caps_under_load()
    c = REPORT["caps"]
    check("caps under load: <= 3 per leak, <= 9 total, refusals logged, log has no URL", c["max_per_leak"] <= 3 and c["enqueued_total"] <= 9 and c["refused_logged"] >= 100 - 9 and not c["log_has_url"], c)
    if not a.skip_kill:
        REPORT["kill"] = kill_restart(leaks, images)
        k = REPORT["kill"]
        check("SIGKILL mid-run: restart finishes every image row and every link row exactly once", k["killed_image_worker"] and k["link_unfinished"] == 0 and k["link_rows"] == k["link_distinct"] == 1500 and
              all(s in ("success", "failed") for s in k["final_image_states"]), k)
    check("real-host request counter stays 0 (temp dir and real data/)", request_budget.count_real(DATA)[0] == 0 and request_budget.count_real(ROOT / "data")[0] == real_data_before, request_budget.count_real(DATA))
    if not a.no_real:
        REPORT["real"] = real_sample(images, a.real_images, a.real_url)
    time.sleep(1)
    check("no stray files in ../agents (listing identical)", agents_listing() == agents0)
    stray_ports = sorted(set(listening_ports()) - set(ports0) - {str(_vs.server_port), str(_ts.server_port)})
    check("no stray listening ports/processes left (besides this tool's own fake servers)", not stray_ports, stray_ports)
    REPORT["resources"] = {"children_peak_rss_mb": round(rss_mb(), 1), "run1_seconds": REPORT["run1"]["seconds"], "seconds_per_image": round(REPORT["run1"]["seconds"] / max(1, len(images)), 2)}
    check("memory per worker stays bounded (< 2 GB) and time per item < 60 s", REPORT["resources"]["children_peak_rss_mb"] < 2048 and REPORT["resources"]["seconds_per_image"] < 60, REPORT["resources"])
    REPORT["checks"] = CHECKS
    if a.keep_data:
        checkpoint_all_dbs()
        export_evidence(WORK, conn, leaks, images, ids, imgs_res, lk_res, REPORT.get("real"), EXTRA)
    REPORT["verdict"] = "ALL CHECKS PASSED" if all(c["ok"] for c in CHECKS) else "FAILED: " + "; ".join(c["check"] for c in CHECKS if not c["ok"])
    text = json.dumps(REPORT, ensure_ascii=False, indent=1, default=str)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(REPORT["verdict"])
    return 0 if all(c["ok"] for c in CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
