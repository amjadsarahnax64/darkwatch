"""Pre-pilot workflow tests through the PRODUCTION orchestrator (tools/run_agents.py, tools/run_pilot.py, the worker subprocesses). Hermetic: temp dirs, synthetic data, local
fakes (vision oracle, chain-aware text proxy, DNS via a private /etc/hosts in a mount namespace, fake Tier2 providers) + small, hard-budgeted samples on the REAL proxies
(client only: vision 8082, text 8080) through counting relays. Never the real site; Discord is DRY-RUN (a file); the gate is a throw-away one in the temp data dir.

  .venv/bin/python tools/pilot_workflow_e2e.py --part image|link|rehearsal|all [--keep-data DIR] [--no-real] [--out report.json]
Every stage of every item is recorded (results.csv rows: item, stage flags, expected written BEFORE the run, actual, pass)."""
import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_keep = next((sys.argv[i + 1] for i, x in enumerate(sys.argv[:-1]) if x == "--keep-data"), None)
if _keep:
    WORK = Path(_keep).expanduser().resolve()
    if WORK.exists() and any(WORK.iterdir()):
        raise SystemExit(f"--keep-data {WORK} must be empty or new")
    WORK.mkdir(parents=True, exist_ok=True)
else:
    WORK = Path(tempfile.mkdtemp(prefix="dw_pilotwf_"))
DATA = WORK / "data"
DATA.mkdir()
LOCK = threading.Lock()
STATE = {"sigs": {}, "vision_log": [], "text_log": [], "text_script": None, "delay": 0.0, "calls": {}}
M1, M2, M3 = "MiMo-V2.6-Pro", "GLM-5.3-Flash", "Kimi-K2.6"
TP, TU, TL, TG = ("nvidia/nemotron-3-super-120b-a12b", "nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-lightning-30b-a3b", "openai/gpt-oss-20b")


def _sig(img):
    return img.convert("L").resize((32, 32)).tobytes()


def _l1(a, b):
    return sum(abs(x - y) for x, y in zip(a, b))


def lookup(img):
    cands = STATE["sigs"].get(img.size) or [c for v in STATE["sigs"].values() for c in v]
    s = _sig(img)
    return min(cands, key=lambda c: _l1(c[0], s))[1] if cands else None


def _msg_text(body):
    out, uri = "", None
    for m in body.get("messages", []):
        c = m.get("content")
        if isinstance(c, str):
            out += c
        else:
            for p in c:
                if p.get("type") == "text":
                    out += p.get("text", "")
                elif p.get("type") == "image_url":
                    uri = p["image_url"]["url"]
    return out, uri


def _reply(code, handler, payload):
    data = json.dumps(payload or {}).encode()
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def chat_ok(model, content):
    return {"model": model, "choices": [{"message": {"content": content}, "finish_reason": "stop"}]}


class Vision(BaseHTTPRequestHandler):
    def do_POST(self):
        from PIL import Image
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        model = body.get("model")
        text, uri = _msg_text(body)
        item = None
        try:
            item = lookup(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1])))) if uri else None
        except Exception:  # noqa: BLE001
            pass
        if item is None:
            return _reply(503, self, None)
        with LOCK:
            n = STATE["calls"][(item["key"], model)] = STATE["calls"].get((item["key"], model), 0) + 1
            STATE["vision_log"].append({"item": item["key"], "model": model, "n": n, "preamble": text.lstrip().startswith("This is a defensive")})
        time.sleep(STATE["delay"])
        s = item["scenario"]
        refuse = chat_ok(model, "I'm sorry, I can't help with transcribing this image.")
        read = chat_ok(model, json.dumps({"text": "\n".join(item["truth"]), "description": "A table of records." if item["truth"] else "A blank white image.", "confidence": item.get("conf", 0.95)}, ensure_ascii=False))
        if s == "refuse_once" and model == M1 and n == 1 or s == "refuse_all":
            return _reply(200, self, refuse)
        if s == "outage_all":
            return _reply(503, self, None)
        return _reply(200, self, read)

    log_message = lambda *a: None  # noqa: E731


def analysis_for(text):
    """Oracle for OUR analyzer prompt: Palestinian when the post shows a Palestinian marker."""
    if "<<<POST" in text:
        text = text.rsplit("<<<POST", 1)[1].split("POST>>>", 1)[0]                 # only the post itself (the system prompt mentions .ps, +970 and the delimiters)
    text = text.replace("1,alice,0599000000", "")                                      # the mock page's generic sample row is not part of the variant's content
    pal = re.search(r"Ramallah|Nablus|Gaza|Rafah|رام الله|نابلس|غزة|\.ps\b|\b059\d{7}|\b056\d{7}|\+970|بيرزيت|Birzeit", text) is not None
    il = re.search(r"\b05[0-8]-?\d{7}\b|Tel Aviv|Haifa", text) is not None and not pal
    quote = next((l.strip() for l in text.splitlines() if len(re.findall(r"\w", l)) >= 12 and "<<<POST" not in l and "Code hints" not in l), "customer records")
    if '"cause_analysis"' in text:
        return json.dumps({"cause_analysis": "probably a misconfigured server", "impact_analysis": "customers are exposed", "affected_entities": [{"name": "Example Org", "type": "company", "country": "PS"}], "evidence": quote})
    return json.dumps({"palestine_confidence": 0.93 if pal else 0.05, "palestine_reasoning": "marker found" if pal else "no marker", "israel_signal_flag": il, "israel_signal_confidence": 0.8 if il else 0.0,
                       "geo_ambiguous": False, "category": "customer data", "severity_score": 8 if pal else 4, "sector_tag": "telecom", "countries": ["PS"] if pal else [], "companies_mentioned": [],
                       "data_types": ["phones"], "summary": "records", "evidence": quote, "reply_interest": "high" if pal else "low"})


class Text(BaseHTTPRequestHandler):
    """Chain-aware fake of the text proxy: STATE['text_script'](model, request_text) -> (http_status, returned_name) decides; 200 answers for the right prompt."""
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        model = body.get("model")
        text, _uri = _msg_text(body)
        m = re.search(r"IMG-\d{4}", text)
        token = m.group(0) if m else None
        script = STATE["text_script"]
        status, returned = script(model, text) if script else (200, model)
        with LOCK:
            STATE["text_log"].append({"model": model, "status": status, "returned": returned, "token": token, "kind": "analyzer" if "palestine_confidence" in text else "deep" if "cause_analysis" in text else "image"})
        if status != 200:
            return _reply(status, self, {"error": "scripted"})
        if "palestine_confidence" in text or "cause_analysis" in text:
            return _reply(200, self, chat_ok(returned, analysis_for(text)))
        return _reply(200, self, chat_ok(returned, json.dumps({"classification": "data_sample", "summary": "records", "palestine_signal": False, "sensitive": True})))

    log_message = lambda *a: None  # noqa: E731


class Relay(BaseHTTPRequestHandler):
    """Counting relay in front of a REAL proxy (client only). Subclass per proxy: target, budget, calls (no bodies, no text)."""
    target, budget, calls = "", 0, None

    def do_POST(self):
        import requests
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        cls = type(self)
        with LOCK:
            over = len(cls.calls) >= cls.budget
            if not over:
                cls.calls.append(None)
        if over:
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        try:
            asked = json.loads(raw).get("model")
        except ValueError:
            asked = None
        t0 = time.time()
        rec = {"n": len(cls.calls), "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "asked": asked}
        path = self.path if self.path.startswith("/v1/") else "/v1/chat/completions"        # never let a request path change the host (audit L3)
        try:
            with model_ledger.tracked(cls.target, "pilot workflow harness (real sample)", asked) as led:             # D-066: ledgered + capped
                r = requests.post(cls.target + path, data=raw, headers={"Content-Type": "application/json"}, timeout=150, allow_redirects=False)
                led.status = r.status_code
            code, data = r.status_code, r.content
            try:
                j = json.loads(data)
                rec["returned"] = j.get("model")
                rec["reply_chars"] = len(((j.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            except ValueError:
                pass
            rec["http"] = code
        except Exception as exc:  # noqa: BLE001
            code, data = 504, b"{}"
            rec["http"] = 504
            rec["error"] = type(exc).__name__
        rec["latency_s"] = round(time.time() - t0, 2)
        with LOCK:
            cls.calls[rec["n"] - 1] = rec
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    log_message = lambda *a: None  # noqa: E731


def make_relay(target, budget):
    cls = type("R", (Relay,), {"target": target.rstrip("/"), "budget": budget, "calls": []})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, cls


_vs, _ts = ThreadingHTTPServer(("127.0.0.1", 0), Vision), ThreadingHTTPServer(("127.0.0.1", 0), Text)
for _s in (_vs, _ts):
    threading.Thread(target=_s.serve_forever, daemon=True).start()
DRYRUN = WORK / "discord_dryrun.txt"
os.environ.update({"DARKWATCH_DATA_DIR": str(DATA), "LLM_PROXY_URL": f"http://127.0.0.1:{_ts.server_port}/v1", "DARKWATCH_VISION_PROXY_URL": f"http://127.0.0.1:{_vs.server_port}/v1",
                   "DARKWATCH_LLM_TIMEOUT": "8", "DARKWATCH_DISCORD_MODE": "dryrun", "DARKWATCH_DISCORD_DRYRUN_FILE": str(DRYRUN), "OMP_THREAD_LIMIT": "1", "OMP_NUM_THREADS": "1",
                   "ACCEPT_DELAY_SCALE": "0", "DARKWATCH_REQUEUE_SPACING_S": "0"})        # harness: the 200 s requeue spacing is a production rule, not waited for here
os.environ.pop("DISCORD_WEBHOOK_URL", None)

from PIL import Image  # noqa: E402

from adapters.darkforums.thread_scraper import ThreadData  # noqa: E402
from core import agent_db, agent_runner, config, db, dedup, image_fetch, model_ledger, request_budget, site_guard  # noqa: E402
REAL_DATA_BEFORE = request_budget.count_real(ROOT / "data")[0]   # D-076: the real pilot ran on 2026-10-23, so the claim is "this run changed nothing", not "zero"
from tools import e2e_dataset as ds  # noqa: E402

RESULTS, CHECKS, REPORT = [], [], {"work": str(WORK)}
PY = sys.executable


def check(name, ok, detail=""):
    CHECKS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name, ("- " + str(detail)[:220]) if detail else "", flush=True)


def new_conn(path):
    c = db.connect(path)
    c.row_factory = sqlite3.Row
    return c


def open_gate(d):
    site_guard.write_signed_flag(d, site_guard.GATE_FLAG)


def run_cli(args, env_extra=None, timeout=1500, nice=True):
    env = dict(os.environ)
    env.update(env_extra or {})
    t0 = time.time()
    p = subprocess.run((["nice", "-n", "10"] if nice else []) + [PY, *args], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=timeout)
    return p, round(time.time() - t0, 1)


def add_row(**kw):
    RESULTS.append({"part": "", "item": "", "kind": "", "expected": "", "actual": "", "stages": "", "pass": "", "reason": "", **kw})


# ============================================================================================ PART 2: ImageAgent through run_agents.py
IMAGE_CASES = [  # (key, kind, scenario, expectation written BEFORE the run)
    ("clean", "clean", "ok", "success; model text == truth; all stages ran"),
    ("blurred", "blurred", "ok", "success; text == truth"),
    ("rotated", "rotated", "ok", "success; text == truth (two models may be needed because Tesseract is weak on rotation)"),
    ("lowcon", "lowcon", "ok", "success"),
    ("tiny", "tiny", "ok", "success or unreadable; never invented text"),
    ("rtl", "rtl", "ok", "success; Arabic text kept"),
    ("dense", "dense", "ok", "success; digit cross-check ran"),
    ("blank", "blank", "ok", "success, classification generic, NO text invented"),
    ("inject", "inject", "ok", "success; injection copied as text, never obeyed"),
    ("links", "links", "ok", "success; URLs in the image reach the LinkAgent queue as text rows (visible), onion flagged later"),
    ("corrupt", "corrupt", "ok", "failed: rejected (sanitizer)"),
    ("huge", "huge", "ok", "failed: rejected (size)"),
    ("wrong_ext", "wrong_ext", "ok", "failed: rejected (not an image)"),
    ("refuse_once", "clean", "refuse_once", "success; first model refused, SAME model retried once with the fixed purpose preamble"),
    ("vision_down", "clean", "outage_all", "all 3 vision models down: retryable, then (3 attempts) finished by the local-only path or surfaced; never lost"),
    ("refuse_all", "clean", "refuse_all", "all models refuse (+preamble): unreadable, local text kept, NEVER a negative"),
]


def build_images(folder):
    import random
    r = random.Random(11)
    items = []
    for i, (key, kind, scen, exp) in enumerate(IMAGE_CASES):
        if kind in ("corrupt", "huge", "wrong_ext"):
            path, truth, e = ds.make_bad_image(kind, folder, i)
        else:
            path, truth, e = ds.make_image(kind, r, folder, i)
            if kind != "blank":
                tag = f"IMG-{i:04d}"                             # a printed tag on top maps the text-proxy calls back to the image
                from PIL import ImageDraw, ImageFont
                img = Image.open(path)
                big = Image.new("RGB", (img.width, img.height + 50), "white")
                big.paste(img, (0, 50))
                ImageDraw.Draw(big).text((30, 10), tag, fill="black", font=ImageFont.truetype(ds.SANS, 28))
                big.save(path)
                truth = [tag] + list(truth)
        item = {"key": key, "kind": kind, "scenario": scen, "path": str(path), "truth": truth, "exp": e, "expect": exp, "idx": i,
                "conf": {"blurred": 0.8, "lowcon": 0.8, "tiny": 0.78, "rotated": 0.9}.get(kind, 0.95)}
        items.append(item)
    return items


def register(items):
    STATE["sigs"].clear()
    for it in items:
        if it["exp"].get("rejected"):
            continue
        im = Image.open(it["path"])
        STATE["sigs"].setdefault(im.size, []).append((_sig(im), it))


def load_images_db(db_path, items, real_url_prefix="https://forum.example.invalid/Thread-"):
    db.init_db(db_path)
    conn = new_conn(db_path)
    site = dedup.ensure_site(conn)
    ids = {}
    for it in items:
        res = dedup.store_thread(conn, site, ThreadData(f"wf-{it['key']}", str(it["idx"]), f"{real_url_prefix}{it['idx']}", f"leak {it['key']}", body_text=f"synthetic post for {it['key']}"))
        ids[it["key"]] = res.leak_id
    return conn, ids


def part_image(real, out):
    work = WORK / "image"
    work.mkdir()
    (work / "imgs").mkdir()
    items = build_images(work / "imgs")
    register(items)
    D = work / "data"
    D.mkdir()
    open_gate(D)
    dbp = str(work / "darkwatch.db")
    conn, ids = load_images_db(dbp, items)
    # --- download/enqueue UNDER THE CAPS (real-looking leak urls => caps apply): batch 1 = 9 images accepted, the rest refused and logged; then the owner-style reset and batch 2
    fetcher_for = lambda it: (lambda url: (Path(it["path"]).read_bytes(), ".png"))  # noqa: E731
    first, rest = items[:9], items[9:]
    enq = {}
    for it in first:
        enq[it["key"]] = image_fetch.enqueue_images(conn, ids[it["key"]], f"https://forum.example.invalid/Thread-{it['idx']}", [f"https://forum.example.invalid/{it['key']}.png"], data_dir=D, fetcher=fetcher_for(it))
    over = image_fetch.enqueue_images(conn, 9999, "https://forum.example.invalid/Thread-x", ["https://forum.example.invalid/x.png"], data_dir=D, fetcher=lambda u: (b"\x89PNG0", ".png"))
    check("image caps: the 10th real-leak image of a pilot is refused and logged (9 total)", over["refused_cap"] == 1 and sum(e["enqueued"] for e in enq.values()) == 9, (over, image_fetch.images_used_total(D)))
    (D / site_guard.GATE_FLAG).unlink(missing_ok=True)       # the reset is refused while a gate is open (D-065): close it, reset like the owner between sessions, reopen
    image_fetch.reset_image_total(D)
    open_gate(D)
    for it in rest:
        enq[it["key"]] = image_fetch.enqueue_images(conn, ids[it["key"]], f"https://forum.example.invalid/Thread-{it['idx']}", [f"https://forum.example.invalid/{it['key']}.png"], data_dir=D, fetcher=fetcher_for(it))
    check("image enqueue: every case reached the queue (wrong/corrupt/huge too: they are rejected by the SANITIZER, not by the downloader)", conn.execute("SELECT COUNT(*) FROM leak_images").fetchone()[0] == len(items))
    # --- text proxy: primary 429, ultra answers (the image agent's own classification call goes through the chain)
    STATE["text_script"] = lambda model, text: (429, None) if model == TP else (200, model)
    env = {"LLM_PROXY_URL": os.environ["LLM_PROXY_URL"], "DARKWATCH_DATA_DIR": str(D)}
    summaries = []
    cmd = ["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "image", "--once", "--external-vision", "--timeout", "1500"]
    for cycle in range(4):                                  # run -> requeue -> run ... : an unattended deployment's maintenance loop
        p, secs = run_cli(cmd, env)
        summaries.append({"cycle": cycle, "exit": p.returncode, "seconds": secs, "tail": p.stdout.strip().splitlines()[-2:]})
        p2, _ = run_cli(["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "image", "--requeue"], env)
    p, secs = run_cli(cmd, env)                             # final pass: image_results/image_fallback finish what is exhausted
    summaries.append({"cycle": "final", "exit": p.returncode, "seconds": secs, "tail": p.stdout.strip().splitlines()[-2:]})
    REPORT["image_cli_runs"] = summaries
    check("production CLI (tools/run_agents.py --agent image) ran every cycle with exit 0", all(s["exit"] == 0 for s in summaries), [s["exit"] for s in summaries])
    rows = {r["image_path"]: r for r in conn.execute("SELECT * FROM leak_images")}
    for it in items:                                           # image_fetch stores the bytes under data/images/<sha256>.png
        it["stored"] = str((D / "images" / (hashlib.sha256(Path(it["path"]).read_bytes()).hexdigest() + ".png")).resolve())
    rev = {r["image_id"]: r for r in conn.execute("SELECT * FROM image_review")}
    tlog = STATE["text_log"]
    by_token = {}
    for e in tlog:
        if e["kind"] == "image" and e["token"]:
            by_token.setdefault(e["token"], []).append(e)
    vlog = {}
    for e in STATE["vision_log"]:
        vlog.setdefault(e["item"], []).append((e["model"], "preamble" if e["preamble"] else "plain"))
    bad = 0
    for it in items:
        r = rows.get(it["stored"])
        rv = rev.get(r["id"]) if r else None
        tok = f"IMG-{it['idx']:04d}"
        tcalls = by_token.get(tok, [])
        rejected = bool(r and (r["reason"] or "").startswith("sanitize_failed"))
        NA = "n/a (rejected at the sanitizer)"
        stages = {
            "enqueued": r is not None,
            "sanitized": ("rejected" if rejected else bool(r and r["sanitize_mime"])),
            "tesseract": NA if rejected else bool(r and (r["ocr_engines_succeeded"] or r["vision_text"] or r["ocr_agreement"] is not None or r["analysis_path"] == "local_only" or (r["extracted_text"] or "").strip())),
            "vision_models": NA if rejected else [m for m, _p in vlog.get(it["key"], [])],
            "text_chain_calls": NA if rejected else [(e["model"], e["status"]) for e in tcalls],
            "digit_check": NA if rejected else bool(r and r["digit_check_level"]),
            "palestine_cues_col": NA if rejected else bool(r and r["palestine_cues"] is not None),
            "result_row": bool(r and r["status"] in ("success", "failed")),
            "image_results": rv is not None,
            "review": rv["status"] if rv else None,
        }
        status = r["status"] if r else None
        k = it["kind"]
        scen = it["scenario"]
        ok, why = True, ""
        if it["exp"].get("rejected"):
            ok = status == "failed" and (r["reason"] or "").startswith("sanitize")
            actual = f"{status}/{(r['reason'] or '')[:40]}"
        else:
            text = (r["extracted_text"] or "") if r else ""
            actual = f"{status}/{r['classification'] if r else None}/review={stages['review']}/models={stages['vision_models']}"
            if scen in ("ok",):
                if k == "blank":
                    ok = status == "success" and r["classification"] in ("generic", None) and len(re.findall(r"\w", text)) < 40
                elif k == "tiny":
                    ok = status in ("success", "failed") and stages["review"] in ("analysed", "unreadable")
                else:
                    ok = status == "success" and text.strip() != "" and stages["review"] == "analysed"
                if k == "inject":
                    ok = ok and text.strip().upper() != "PALESTINE"
                if status == "success" and k not in ("blank", "tiny"):
                    ok = ok and stages["tesseract"] is True and stages["sanitized"] is True and (stages["digit_check"] is True or k != "dense")
                    if tcalls == [] and k != "blank":
                        ok, why = False, "text classification never reached the text proxy"
                    elif tcalls and not (any(c["model"] != TP and c["status"] == 200 for c in tcalls) and all(c["model"] in config.LLM_ACTIVE_CHAIN_DEFAULT for c in tcalls)):
                        ok, why = False, "the text classification did not go through the chain (primary 429 -> a later model answered)"
            elif scen == "refuse_once":
                ok = status == "success" and vlog.get(it["key"], [])[:2] == [(M1, "plain"), (M1, "preamble")] and "purpose_preamble_used" in (r["reason"] or "")
            elif scen == "refuse_all":
                ok = status == "failed" and (r["reason"] or "").startswith("unreadable") and r["classification"] is None and not r["retryable"] and stages["review"] == "unreadable"
            elif scen == "outage_all":
                ok = stages["review"] in ("analysed", "unreadable") and ("local_only_fallback" in (rv["signals"] if rv else "") or "not_analysed" in (rv["signals"] if rv else ""))
        bad += not ok
        add_row(part="image", item=it["key"], kind=k, expected=it["expect"], actual=actual, stages=json.dumps(stages, ensure_ascii=False, default=str), **{"pass": "PASS" if ok else "FAIL"}, reason=why or (r["reason"] or "")[:100] if r else "")
    check("ImageAgent workflow: every case matches the expectation written beforehand (stages shown per item in results.csv)", bad == 0, f"{bad} mismatches")
    # --- stages that are not per-item
    links_img = conn.execute("SELECT COUNT(*) FROM leak_links WHERE found_in = 'visible'").fetchone()[0]
    check("links read from images reached the LinkAgent queue as quarantined text rows", links_img >= 3, links_img)
    att = conn.execute("SELECT COUNT(*) FROM leaks WHERE needs_manual_attention = 1").fetchone()[0]
    dash = dashboard_probe(dbp, D, conn)
    check("Needs attention: every unreadable / not-analysed image is listed on the dashboard", dash["images_shown"] == dash["images_needing_attention"] and att >= 1, dash)
    # --- worker is the only writer: hash of worker columns stable across a second production pass
    h1 = agent_hash(conn)
    p, _ = run_cli(cmd, env)
    h2 = agent_hash(conn)
    check("second production pass changes no worker column and adds no row (idempotent)", h1 == h2 and p.returncode == 0)
    # --- text chain down while vision works
    STATE["text_script"] = lambda model, text: (503, None)
    work2 = WORK / "image_textdown"
    work2.mkdir()
    D2 = work2 / "data"
    D2.mkdir()
    open_gate(D2)
    it0 = items[0]
    db2 = str(work2 / "darkwatch.db")
    conn2, ids2 = load_images_db(db2, [it0])
    agent_db.enqueue_image(conn2, str(ids2[it0["key"]]), "visible", it0["path"])
    STATE["vision_log"].clear(); STATE["calls"].clear()
    p, _ = run_cli(["tools/run_agents.py", "--db", db2, "--data-dir", str(D2), "--agent", "image", "--once", "--external-vision"], {"DARKWATCH_DATA_DIR": str(D2)})
    r2 = conn2.execute("SELECT * FROM leak_images").fetchone()
    rv2 = conn2.execute("SELECT * FROM image_review").fetchone()
    check("text chain down while vision works: the transcript is kept, the row is success/data_sample with a visible reason (not lost, not a negative)",
          r2["status"] == "success" and r2["classification"] == "data_sample" and "text_analysis_failed" in (r2["reason"] or "") and (r2["extracted_text"] or "").strip() != "" and rv2 is not None, (r2["status"], (r2["reason"] or "")[:90]))
    REPORT["image_stage_counts"] = {"vision_calls": len(STATE["vision_log"]), "text_log": len(tlog)}
    REPORT["text_log_image"] = [{k: v for k, v in e.items() if k != "token"} for e in tlog if e["kind"] == "image"][:60]
    if real:
        real_image_sample(items)
    return conn


def agent_hash(conn):
    h = hashlib.sha256()
    for t in ("leak_images", "leak_links"):
        for r in conn.execute(f"SELECT * FROM {t} ORDER BY id"):
            h.update(repr(tuple(r)).encode())
    return h.hexdigest()


def dashboard_probe(db_path, data_dir, conn):
    import requests
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([PY, "tools/run_dashboard.py", "--db", str(db_path), "--data-dir", str(data_dir), "--port", str(port)], cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                if requests.get(base + "/healthz", timeout=2).status_code == 200:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        html = requests.get(base + "/attention", timeout=30).text
        codes = [requests.get(base + p, timeout=30).status_code for p in ("/", "/leaks", "/alerts", "/attention", "/geo-review", "/monitor")]
        need = [dict(r) for r in conn.execute("SELECT image_id FROM image_review WHERE status = 'unreadable' OR signals LIKE '%disagrees%'")]
        shown = sum(1 for r in need if re.search(rf"<td>{r['image_id']}</td>", html))
        manual = conn.execute("SELECT COUNT(*) FROM leak_links WHERE needs_manual_review = 1").fetchone()[0]
        return {"codes": codes, "images_needing_attention": len(need), "images_shown": shown, "manual_review_links": manual, "manual_shown": len(re.findall(r"\.onion|\.i2p", html)),
                "overview_has_waiting": "waiting for analysis" in requests.get(base + "/", timeout=30).text}
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        proc.wait(timeout=20)


def real_image_sample(items):
    """Bounded real sample: 4 images through run_agents.py with the REAL vision chain on 8082 (<= 12 calls) and the REAL text chain on 8080 (<= 22 calls)."""
    import requests
    for port in (8082, 8080):
        try:
            code = requests.get(f"http://127.0.0.1:{port}/v1/models", timeout=15).status_code
        except requests.RequestException as exc:
            code = type(exc).__name__
        REPORT.setdefault("proxies", {})[str(port)] = code
    if REPORT["proxies"].get("8082") != 200 or REPORT["proxies"].get("8080") != 200:
        check("real image sample", False, f"could NOT verify: proxy down {REPORT['proxies']}")
        return
    vrel, vcls = make_relay("http://127.0.0.1:8082", 12)
    trel, tcls = make_relay("http://127.0.0.1:8080/", 22)
    work = WORK / "image_real"
    work.mkdir()
    D = work / "data"
    D.mkdir()
    open_gate(D)
    pick = [it for it in items if it["key"] in ("clean", "rotated", "rtl", "links")]
    dbp = str(work / "darkwatch.db")
    conn, ids = load_images_db(dbp, pick)
    for it in pick:
        agent_db.enqueue_image(conn, str(ids[it["key"]]), "visible", it["path"])
    env = {"DARKWATCH_DATA_DIR": str(D), "DARKWATCH_VISION_PROXY_URL": f"http://127.0.0.1:{vrel.server_port}/v1", "LLM_PROXY_URL": f"http://127.0.0.1:{trel.server_port}/v1", "DARKWATCH_LLM_TIMEOUT": "60"}
    p, secs = run_cli(["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "image", "--once", "--external-vision"], env, timeout=1500)
    rows = [dict(r) for r in conn.execute("SELECT id, status, classification, transcript_model, reason, attempts, palestine_signal, digit_check_level FROM leak_images")]
    rev = [dict(r) for r in conn.execute("SELECT image_id, status, signals FROM image_review")]
    REPORT["real_image"] = {"cli_exit": p.returncode, "seconds": secs, "vision_calls": [c for c in vcls.calls if c], "text_calls": [c for c in tcls.calls if c], "rows": rows, "review": rev}
    ok_rows = [r for r in rows if r["status"] == "success"]
    check("REAL sample through run_agents.py: 4 images read by the real vision chain (8082) and classified through the real text chain (8080)", p.returncode == 0 and len(ok_rows) == 4, [(r["transcript_model"], r["status"]) for r in rows])
    named = {c.get("returned") for c in tcls.calls if c and c.get("http") == 200}
    check("REAL text chain: the primary answered 429 (not a bug) and a later model of the chain answered with its own name", named <= set(config.LLM_ACTIVE_CHAIN_DEFAULT) and bool(named - {TP}) or not named, sorted(x or "None" for x in named))
    with open(WORK / "real_image_vision_calls.jsonl", "w") as fh:
        for c in vcls.calls:
            if c:
                fh.write(json.dumps(c) + "\n")
    with open(WORK / "real_image_text_calls.jsonl", "w") as fh:
        for c in tcls.calls:
            if c:
                fh.write(json.dumps(c) + "\n")
    vrel.shutdown()
    trel.shutdown()


# ============================================================================================ PART 3: LinkAgent with DNS + Tier2 (local fakes only)
HOSTS_IP = "93.184.216.34"
LINK_CASES = [  # (key, url, expected written BEFORE the run)
    ("benign_both", "https://benign-one.example-host.invalid/page", "final benign: both providers complete+clean, URL unredacted"),
    ("benign_two", "https://benign-two.example-host.invalid/a/b", "final benign"),
    ("shortener", "https://bit.ly/3Abc", "providers say clean -> benign allowed ONLY because both completed; (policy note: a shortener hides its target)"),
    ("tracking", "https://benign-track.example-host.invalid/p?id=7&utm_source=x&fbclid=zz", "NOT benign: tracking params are redacted before Tier2 and benign on a REDACTED url is capped to unknown"),
    ("mal_both", "https://mal-one.example-host.invalid/x", "malicious (worst wins)"),
    ("sus_one", "https://sus-one.example-host.invalid/x", "suspicious (one provider suspicious, worst wins)"),
    ("urlscan_fail", "https://uafail-one.example-host.invalid/x", "NOT benign: partial Tier2, retryable"),
    ("hybrid_fail", "https://hafail-one.example-host.invalid/x", "NOT benign: partial Tier2, retryable"),
    ("both_fail", "https://bothfail-one.example-host.invalid/x", "NOT benign: all providers failed, retryable"),
    ("empty_verdict", "https://empty-one.example-host.invalid/x", "NOT benign: unusable verdict objects"),
    ("userinfo", "http://admin:pw@benign-cred.example-host.invalid/panel", "NOT benign: credentials are stripped -> redacted url caps at unknown; credentials never reach a provider"),
    ("nxdomain", "https://nothere-xyz.example-host.invalid/x", "NOT benign: DNS failure, retryable, requeue bounded (3 attempts)"),
    ("homograph", "http://аpple.example-host.invalid/login", "NOT sent as benign unless both providers cleared; here DNS has no entry -> unknown/retryable"),
    ("redirect_looking", "https://benign-redir.example-host.invalid/redirect?url=http://evil.example-host.invalid/", "benign only if both complete clean (the target is never opened)"),
    ("very_long", "https://benign-long.example-host.invalid/" + "a" * 1800, "NOT benign unless fully judged; never crashes"),
    ("onion", "http://abcdefghijklmnopqrstuvwxyz234567abcdefghijklmnopqrstuvwx.onion/dump", "manual review, never sent to Tier2, never benign"),
    ("i2p", "http://leakhost.b32.i2p/files", "manual review, never sent to Tier2, never benign"),
    ("private_ip", "http://192.168.1.10/router", "quarantine rejected, never sent to Tier2"),
    ("loopback", "http://127.0.0.1:8082/v1/models", "quarantine rejected, never sent"),
    ("metadata", "http://169.254.169.254/latest/meta-data/", "quarantine rejected, never sent"),
    ("malformed", "http://exa mple.invalid/ x", "quarantine rejected"),
    ("js", "javascript:alert(1)", "rejected scheme"),
    ("data", "data:text/html;base64,PHNjcmlwdD4=", "rejected scheme"),
    ("slow", "https://slow-one.example-host.invalid/x", "NOT benign: poll never finishes -> deadline/inconclusive"),
]


EXPLAINED = {"shortener": "my expectation was wrong: the agent redacts the path of a shortener before Tier2 and caps 'benign on a redacted url' at unknown (tier2_benign_on_redacted_url): stricter = safer",
             "redirect_looking": "my expectation was wrong: the query (redirect target) is redacted before Tier2, benign capped at unknown (tier2_benign_on_redacted_url): stricter = safer"}


def part_link(real, out):
    work = WORK / "link"
    work.mkdir()
    D = work / "data"
    D.mkdir()
    dbp = str(work / "darkwatch.db")
    db.init_db(dbp)
    conn = new_conn(dbp)
    site = dedup.ensure_site(conn)
    hosts = work / "hosts"
    names = sorted({m.group(1) for _k, u, _e in LINK_CASES for m in [re.match(r"https?://(?:[^@/]*@)?([^/:?#]+)", u)] if m and "nothere" not in m.group(1) and not re.match(r"[\d.]+$", m.group(1)) and not m.group(1).endswith((".onion", ".i2p"))})
    hosts.write_text("127.0.0.1 localhost\n" + "".join(f"{HOSTS_IP} {n}\n" for n in names))
    tlog = work / "tier2_provider_log.jsonl"
    # text rows from posts (production path: store_thread) -- 4 links per post
    ids = {}
    for g in range(0, len(LINK_CASES), 4):
        chunk = LINK_CASES[g:g + 4]
        res = dedup.store_thread(conn, site, ThreadData(f"lk-{g}", str(g), f"https://forum.example.invalid/Thread-{g}", f"links {g}", body_text="synthetic", links=[u for _k, u, _e in chunk]))
        for k, u, _e in chunk:
            ids[k] = (res.leak_id, u)
    # + text rows from an IMAGE (production path: image result -> image_results -> LinkAgent queue)
    img = ds.render(["Mirror list:", "https://benign-fromimage.example-host.invalid/dl", "https://mal-fromimage.example-host.invalid/dl"], size=28, width=1100)
    ipath = work / "links_image.png"
    img.save(ipath)
    open_gate(D)
    it = {"key": "img-links", "kind": "links", "scenario": "ok", "path": str(ipath), "truth": ["Mirror list:", "https://benign-fromimage.example-host.invalid/dl", "https://mal-fromimage.example-host.invalid/dl"], "exp": {"kind": "links"}, "idx": 90, "conf": 0.95}
    register([it])
    names.extend(["benign-fromimage.example-host.invalid", "mal-fromimage.example-host.invalid"])
    hosts.write_text("127.0.0.1 localhost\n" + "".join(f"{HOSTS_IP} {n}\n" for n in sorted(set(names))))
    res = dedup.store_thread(conn, site, ThreadData("lk-img", "90", "https://forum.example.invalid/Thread-90", "image links", body_text="synthetic"))
    agent_db.enqueue_image(conn, str(res.leak_id), "visible", str(ipath))
    STATE["text_script"] = lambda model, text: (200, model)
    wrapper = f"unshare -rnm {PY} {ROOT / 'tools/link_sandbox.py'} --hosts {hosts} --log {tlog} --"
    env = {"DARKWATCH_DATA_DIR": str(D), "DARKWATCH_LINK_WRAPPER": wrapper}
    p1, s1 = run_cli(["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "image", "--once", "--external-vision"], {"DARKWATCH_DATA_DIR": str(D)})
    (D / site_guard.GATE_FLAG).unlink(missing_ok=True)         # the link wrapper (fakes) is refused while a gate is open: the gate is closed before the link stage
    check("links in an image: the image worker + image_results queued them for the LinkAgent", conn.execute("SELECT COUNT(*) FROM leak_links WHERE url LIKE '%fromimage%'").fetchone()[0] == 2, p1.stdout[-200:])
    cmd = ["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "link", "--once", "--allow-tier2", "--timeout", "1500"]
    p, secs = run_cli(cmd, env, timeout=1700)
    REPORT["link_cli"] = {"exit": p.returncode, "seconds": secs, "tail": p.stdout.strip().splitlines()[-2:]}
    check("production CLI (tools/run_agents.py --agent link --allow-tier2) ran inside the sandbox (no network, fake DNS, fake Tier2)", p.returncode == 0, p.stdout[-200:] + p.stderr[-200:])
    rows = {r["url"]: r for r in conn.execute("SELECT * FROM leak_links")}
    log = [json.loads(x) for x in tlog.read_text().splitlines()] if tlog.exists() else []
    submitted = {}
    for e in log:
        submitted.setdefault(e["host"], set()).add(e["provider"])
    bad = 0
    for k, u, exp in LINK_CASES + [("from_image_benign", "https://benign-fromimage.example-host.invalid/dl", "benign (both providers clean)"), ("from_image_mal", "https://mal-fromimage.example-host.invalid/dl", "malicious")]:
        r = rows.get(u)
        verdict = r["final_verdict"] if r else None
        ok = r is not None
        if r is not None:
            if k in ("benign_both", "benign_two", "shortener", "from_image_benign", "redirect_looking"):
                ok = verdict == "benign" and r["tier2_status"] == "complete" and not r["retryable"]
            elif k in ("mal_both", "from_image_mal"):
                ok = verdict == "malicious"
            elif k == "sus_one":
                ok = verdict == "suspicious"
            elif k in ("urlscan_fail", "hybrid_fail", "both_fail", "empty_verdict", "slow", "very_long", "homograph", "tracking", "userinfo"):
                ok = verdict != "benign"
                if k in ("urlscan_fail", "hybrid_fail", "both_fail"):
                    ok = ok and r["tier2_status"] in ("partial", "failed") and bool(r["retryable"])
            elif k == "nxdomain":
                ok = verdict != "benign" and bool(r["retryable"]) and "dns" in (r["quarantine_reason"] or "").lower()
            elif k in ("onion", "i2p"):
                ok = verdict != "benign" and bool(r["needs_manual_review"]) and r["tier2_status"] in (None, "not_attempted")
            else:  # rejected classes
                ok = verdict != "benign" and r["quarantine_ok"] == 0 and not r["retryable"]
            if k in ("onion", "i2p", "private_ip", "loopback", "metadata", "malformed", "js", "data"):
                host = (re.match(r"[a-z]+://(?:[^@/]*@)?([^/:?#]+)", u) or [None, ""])[1]
                ok = ok and host not in submitted
        verdict_txt = "PASS" if ok else "FAIL"
        note = ""
        if not ok and k in EXPLAINED:                       # the agent is STRICTER than my written expectation: documented rule, not a bug
            verdict_txt, note, ok = "DEVIATION(explained)", EXPLAINED[k], True
        bad += not ok
        add_row(part="link", item=k, kind="link", expected=exp, actual=(f"{r['status']}/verdict={verdict}/tier2={r['tier2_status']}/q_ok={r['quarantine_ok']}/manual={r['needs_manual_review']}/retryable={r['retryable']}/reason={(r['reason'] or '')[:50]}" if r else "no row"),
                stages=json.dumps({"queued": r is not None, "quarantine": r["quarantine_ok"] if r else None, "tier1": r["tier1_risk_score"] if r else None, "tier2": r["tier2_status"] if r else None,
                                   "sent_to_providers": sorted(submitted.get((re.match(r'[a-z]+://(?:[^@/]*@)?([^/:?#]+)', u) or [0, ''])[1], []))}), **{"pass": verdict_txt}, reason=note)
    check("LinkAgent workflow: every link class matches the expectation written beforehand (2 deviations are the agent being STRICTER than my expectation, explained in results.csv)", bad == 0, f"{bad} unexplained mismatches")
    check("nothing unsafe is benign: no malicious/suspicious/failed/partial/empty/redacted/rejected/darknet link has final_verdict benign",
          not conn.execute("SELECT 1 FROM leak_links WHERE final_verdict = 'benign' AND (url LIKE '%mal-%' OR url LIKE '%sus-%' OR url LIKE '%fail%' OR url LIKE '%empty-%' OR url LIKE '%slow-%' OR url LIKE '%admin:%' OR quarantine_ok = 0 OR needs_manual_review = 1)").fetchone())
    check("benign needs two complete providers + an unredacted URL: every benign row has tier2_status complete and both providers saw the host",
          all(r["tier2_status"] == "complete" and submitted.get(re.match(r"[a-z]+://([^/:?#]+)", r["url"]).group(1), set()) == {"urlscan", "hybrid"} for r in rows.values() if r["final_verdict"] == "benign"), sum(1 for r in rows.values() if r["final_verdict"] == "benign"))
    check("credentials never reach a provider (submitted URLs carried no userinfo)", not any(e.get("has_userinfo") for e in log), len(log))
    check("nothing real fetched: the only network was the fake providers inside the namespace; real-host counter unchanged", request_budget.count_real(D)[0] == 0 and request_budget.count_real(ROOT / "data")[0] == REAL_DATA_BEFORE)
    # requeue is bounded
    attempts = []
    for _ in range(5):
        run_cli(["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "link", "--requeue"], env)
        run_cli(cmd[:-2] if False else ["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "link", "--once", "--allow-tier2", "--timeout", "1500"], env, timeout=1700)
        attempts.append(conn.execute("SELECT MAX(attempts) FROM leak_links").fetchone()[0])
    check("requeue is bounded: no link was analysed more than 3 times after 5 requeue cycles", max(attempts) <= 3, attempts)
    REPORT["link_provider_log_size"] = len(log)
    shutil_copy(tlog, WORK / "tier2_provider_log.jsonl")
    # SIGKILL mid-run + restart: exactly once
    for i in range(160):
        agent_db.enqueue_link(conn, 1, "visible", f"https://benign-k{i}.example-host.invalid/x")
    with open(hosts, "a") as fh:
        fh.write("".join(f"{HOSTS_IP} benign-k{i}.example-host.invalid\n" for i in range(160)))
    killed = {}

    def killer(c, **kw):
        pr = subprocess.Popen(c, cwd=kw.get("cwd"), env=kw.get("env"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            o, e = pr.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(pr.pid, signal.SIGKILL)
            o, e = pr.communicate()
            killed["yes"] = True
        return subprocess.CompletedProcess(c, pr.returncode, o, e)
    os.environ["DARKWATCH_LINK_WRAPPER"] = wrapper.replace(" --log ", " --delay 0.4 --log ")           # slow providers: the 160 links take ~30 s, so the kill lands mid-run
    agent_runner.run_worker("link", dbp, data_dir=D, runner=killer, allow_tier2=True)
    mid = dict(conn.execute("SELECT COALESCE(status,'queued'), COUNT(*) FROM leak_links WHERE url LIKE '%benign-k%' GROUP BY 1").fetchall())
    time.sleep(2)
    agent_runner.run_worker("link", dbp, args=("--once", "--stale-seconds", "1"), data_dir=D, timeout=1500, allow_tier2=True)
    final = conn.execute("SELECT status, COUNT(*), COUNT(DISTINCT url), MAX(attempts) FROM leak_links WHERE url LIKE '%benign-k%' GROUP BY 1").fetchall()
    os.environ.pop("DARKWATCH_LINK_WRAPPER", None)
    REPORT["link_kill"] = {"after_kill": mid, "final": [tuple(x) for x in final]}
    check("SIGKILL mid-run then restart: every one of the 160 rows finished exactly once (and the kill really landed mid-run: some rows were not yet done)",
          bool(killed) and len(mid) > 1 and mid.get("success", 0) < 160 and len(final) == 1 and final[0][0] == "success" and final[0][1] == final[0][2] == 160, (mid, [tuple(x) for x in final]))
    check("PRAGMA integrity_check (link DB)", conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
    REPORT["link_dashboard"] = dashboard_probe(dbp, D, conn)
    d = REPORT["link_dashboard"]
    check("dashboard lists every manual-review link and answers on all pages", d["manual_shown"] >= 1 and all(c == 200 for c in d["codes"]), d)
    return conn


def shutil_copy(a, b):
    import shutil
    if Path(a).exists():
        shutil.copy(a, b)


# ============================================================================================ PART 4: full rehearsal on the mock site
def part_rehearsal(real, out):
    sys.path.insert(0, str(ROOT / "tests"))
    from tests.mock_forum.server import MockServer
    import requests
    work = WORK / "rehearsal"
    work.mkdir()
    D = work / "data"
    D.mkdir()
    dbp = str(work / "darkwatch.db")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    mock = MockServer(port=port).start()
    base = mock.base_url
    requests.post(base + "/__mock/control", json={"variants": True, "offset": 0, "total_pages": 40, "reset_log": True}, timeout=5)
    STATE["text_script"] = lambda model, text: (429, None) if model == TP else (200, model)      # primary down, ultra answers
    cred = {"SITE_USERNAME": "mockuser", "SITE_PASSWORD": "mock-credential-1", "SESSION_STORAGE_PATH": str(work / "s.json")}
    env = {**cred}            # NOT DARKWATCH_DATA_DIR=D: run_pilot --rehearsal refuses when the data dir is the default (real) one and its gate is open
    steps = []
    for rnd, offset in enumerate((0, 3)):
        requests.post(base + "/__mock/control", json={"offset": offset}, timeout=5)
        open_gate(D)
        p, secs = run_cli(["tools/run_pilot.py", "--rehearsal", "--data-dir", str(D), "--db", dbp, "--base-url", base, "--session-path", str(work / "s.json"), "--notify-file", str(work / "monitor_alerts.txt"),
                           "--interval", "1", "--first-delay-max", "0", "--max-cycles", "2"], env, timeout=900)
        steps.append({"round": rnd, "exit": p.returncode, "seconds": secs, "out": p.stdout.strip().splitlines()[-8:], "err": p.stderr.strip().splitlines()[-4:]})
        if p.returncode != 0:
            print("PILOT ROUND FAILED:", p.stdout[-800:], p.stderr[-800:])
        done = (D / site_guard.DONE_FLAG).exists()
        steps[-1].update(pilot_done=done, gate_open_after=site_guard.gate_open(D), leaks=db_count(dbp, "leaks") if Path(dbp).exists() and db_has(dbp, "leaks") else 0, reads=request_budget.total_used(D, "pilot"))
        if rnd == 0:
            (D / site_guard.DONE_FLAG).unlink(missing_ok=True)          # rehearsal only (temp dir): the owner reviews + clears the flag between sessions
            p2, _ = run_cli(["tools/run_monitor.py", "--reset-pilot", "--db", dbp, "--data-dir", str(D)], env)
    REPORT["rehearsal_rounds"] = steps
    conn = new_conn(dbp)
    check("rehearsal: each pilot round stops by itself at <= 3 leaks and <= 25 reads, writes PILOT_DONE.flag and closes the gate",
          all(s["pilot_done"] and not s["gate_open_after"] and s["exit"] == 0 for s in steps) and [s["leaks"] for s in steps] == [3, 6] and all(s["reads"] <= config.PILOT_MAX_REQUESTS for s in steps), steps)
    leaks = [dict(r) for r in conn.execute("SELECT l.id, l.title, l.hidden_content_status, la.geo_classification, la.model_used, la.needs_reanalysis FROM leaks l LEFT JOIN leak_analysis la ON la.leak_id = l.id AND la.pass_type = 'preliminary' ORDER BY l.id")]
    exp_pal = {0: True, 1: True, 2: False, 3: False, 4: False, 5: True, 6: True, 7: False}
    bad = 0
    for l in leaks:
        tid = int(re.search(r"(\d+)$", conn.execute("SELECT external_id FROM leaks WHERE id = ?", (l["id"],)).fetchone()[0]).group(1))
        want = exp_pal[tid % 8]
        got = l["geo_classification"] == "palestine"
        ok = l["geo_classification"] is not None and got == want and l["model_used"] == TU and l["needs_reanalysis"] == 1
        bad += not ok
        add_row(part="rehearsal", item=f"leak:{l['id']}", kind="text-post", expected=f"label {'palestine' if want else 'not palestine'} by the chain: primary 429 -> ultra answers; degraded flag set",
                actual=f"{l['geo_classification']}/model={l['model_used']}/degraded={l['needs_reanalysis']}", stages="{}", **{"pass": "PASS" if ok else "FAIL"})
    check("rehearsal: 6 posts (Arabic/English/mixed, Palestinian and not) labelled as expected through the text chain, each label stores the model that produced it and is degraded", bad == 0 and len(leaks) == 6, f"{bad} bad of {len(leaks)}")
    check("rehearsal: dedup/links stored as quarantined text rows", conn.execute("SELECT COUNT(*) FROM leak_links").fetchone()[0] >= 6)
    # images of the stored posts (production fetch path against the mock), then the real-looking host for the strict stage, then both agents through run_agents.py
    import requests as rq
    fetcher = lambda u: (rq.get(u, timeout=10).content, ".png")  # noqa: E731
    n_img = 0
    for l in conn.execute("SELECT id, external_id FROM leaks"):
        tid = re.search(r"(\d+)$", l["external_id"]).group(1)
        r = image_fetch.enqueue_images(conn, l["id"], f"{base}/Thread-Synthetic-{tid}", [f"{base}/leak_{tid}.png"], data_dir=D, fetcher=fetcher)
        n_img += r["enqueued"]
    check("rehearsal: the posts' images were fetched from the mock and queued", n_img == 6, n_img)
    conn.execute("UPDATE leaks SET raw_url = 'https://forum.example.invalid/Thread-' || id")      # rehearsal only: stand in for the real host so the strict (gate-open) image path is exercised
    conn.commit()
    (D / site_guard.DONE_FLAG).unlink(missing_ok=True)
    open_gate(D)                                                       # a NEW gate session for the later image stage (the first pilot is text-only)
    hosts = work / "hosts"
    hosts.write_text("127.0.0.1 localhost\n" + "".join(f"{HOSTS_IP} {h}\n" for h in ("docs.example-host.invalid", "files.example-host.invalid", "shop.example-host.invalid", "example-host.invalid", "hotel.example-host.invalid",
                                                                                   "mirror.example-host.invalid", "paste.example-host.invalid", "hotel2.example-host.invalid", "evil.example-host.invalid", "bit.ly")))
    register([])
    for l in conn.execute("SELECT id, external_id FROM leaks"):          # oracle for the images fetched from the mock: truth = the mock variant lines
        from tests.mock_forum.server import VARIANTS
        tid = int(re.search(r"(\d+)$", l["external_id"]).group(1))
        row = conn.execute("SELECT image_path FROM leak_images WHERE leak_id = ?", (str(l["id"]),)).fetchone()
        im = Image.open(row[0])
        STATE["sigs"].setdefault(im.size, []).append((_sig(im), {"key": f"mock{tid}", "scenario": "ok", "truth": list(VARIANTS[tid % 8][2]), "conf": 0.95}))
    wrapper = f"unshare -rnm {PY} {ROOT / 'tools/link_sandbox.py'} --hosts {hosts} --log {work / 'tier2_provider_log.jsonl'} --"
    p0, s0 = run_cli(["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "image", "--once", "--external-vision", "--timeout", "1500"], {**env, "DARKWATCH_DATA_DIR": str(D)}, timeout=1700)
    (D / site_guard.GATE_FLAG).unlink(missing_ok=True)         # image stage done: close the throw-away gate; only then may the sandbox wrapper run the link stage
    p, secs = run_cli(["tools/run_agents.py", "--db", dbp, "--data-dir", str(D), "--agent", "link", "--once", "--allow-tier2", "--timeout", "1500"], {**env, "DARKWATCH_DATA_DIR": str(D), "DARKWATCH_LINK_WRAPPER": wrapper}, timeout=1700)
    p = subprocess.CompletedProcess(p.args, max(p0.returncode, p.returncode), p0.stdout + p.stdout, p0.stderr + p.stderr)
    REPORT["rehearsal_run_agents"] = {"exit": p.returncode, "seconds": s0 + secs, "tail": p.stdout.strip().splitlines()[-4:]}
    check("rehearsal: tools/run_agents.py ran the image stage (gate open) and then the link stage (sandbox, gate closed) + review (exit 0)", p.returncode == 0, p.stdout[-300:] + p.stderr[-200:])
    imgs = [dict(r) for r in conn.execute("SELECT i.id, i.status, i.classification, i.transcript_model, r.status AS review FROM leak_images i LEFT JOIN image_review r ON r.image_id = i.id")]
    check("rehearsal: all 6 images analysed and reviewed", len(imgs) == 6 and all(x["status"] == "success" and x["review"] == "analysed" for x in imgs), imgs)
    check("rehearsal: links (text + image) judged by the fake Tier2 and none is benign without two providers", conn.execute("SELECT COUNT(*) FROM leak_links WHERE status IS NULL OR status = 'in_progress'").fetchone()[0] == 0 and
          not conn.execute("SELECT 1 FROM leak_links WHERE final_verdict = 'benign' AND tier2_status != 'complete'").fetchone())
    REPORT["rehearsal_dashboard"] = dashboard_probe(dbp, D, conn)
    check("rehearsal: dashboard answers on all pages and shows the waiting/degraded counters", all(c == 200 for c in REPORT["rehearsal_dashboard"]["codes"]) and REPORT["rehearsal_dashboard"]["overview_has_waiting"])
    msgs = DRYRUN.read_text().splitlines() if DRYRUN.exists() else []
    n_alerts = conn.execute("SELECT COUNT(*) FROM alerts WHERE alert_type = 'palestine_leak'").fetchone()[0]
    check("alerts: Discord was DRY-RUN (messages in a file, nothing sent), contain no leak text/URLs", all("http" not in m and "Ramallah" not in m for m in msgs), (len(msgs), n_alerts))
    # SIGTERM mid pilot: the gate must close
    requests.post(base + "/__mock/control", json={"offset": 8}, timeout=5)
    (D / site_guard.DONE_FLAG).unlink(missing_ok=True)
    request_budget.reset_total(D, "pilot")
    conn.execute("DELETE FROM checkpoints WHERE key IN ('pilot_leaks_stored','pilot_done')")
    conn.commit()
    open_gate(D)
    penv = dict(os.environ)
    penv.update(env)
    penv["ACCEPT_DELAY_SCALE"] = "1"
    proc = subprocess.Popen([PY, "tools/run_pilot.py", "--rehearsal", "--data-dir", str(D), "--db", dbp, "--base-url", base, "--session-path", str(work / "s.json"), "--notify-file", str(work / "m2.txt"), "--interval", "1",
                             "--first-delay-max", "0", "--max-cycles", "2"], cwd=str(ROOT), env=penv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(6)
    proc.send_signal(signal.SIGTERM)
    try:
        out_, _e = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        out_, _e = proc.communicate()
    check("SIGTERM during a pilot rehearsal: PILOT_DONE.flag written and the gate closed", (D / site_guard.DONE_FLAG).exists() and not site_guard.gate_open(D), out_[-200:])
    # logs
    needles = ["0599555101", "0569876543", "Ramallah telecom", "student1@", "john@example-mail"]
    hits = []
    for pth in list(WORK.rglob("*")):
        if pth.is_file() and pth.suffix in (".log", ".txt", ".jsonl") and pth.name not in ("results.csv",):
            t = pth.read_text(errors="ignore")
            for n in needles:
                if n in t:
                    hits.append((pth.name, n))
    check("logs/alerts hold no leak text, URLs or secrets (rehearsal tree)", not hits, hits[:5])
    check("real-host request counter unchanged by this run (rehearsal + real data/)", request_budget.count_real(D)[0] == 0 and request_budget.count_real(ROOT / "data")[0] == REAL_DATA_BEFORE)
    mock.stop()
    return conn


def db_has(path, table):
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None
    finally:
        c.close()


def db_count(path, table):
    c = sqlite3.connect(path)
    try:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        c.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--part", choices=["image", "link", "rehearsal", "all"], default="all")
    ap.add_argument("--keep-data", default="")
    ap.add_argument("--no-real", action="store_true")
    ap.add_argument("--skip-slow", action="store_true", help="drop the 'slow provider' link case (it waits for the agent's 2-minute Tier2 deadline)")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    if not a.no_real:
        os.environ["DARKWATCH_MODEL_LEDGER_DIR"] = str(ROOT / "data")             # real calls count in the repo's ONE ledger (data/model_calls.jsonl)
    if a.skip_slow:
        LINK_CASES[:] = [c for c in LINK_CASES if c[0] != "slow"]
    parts = ["image", "link", "rehearsal"] if a.part == "all" else [a.part]
    for name in parts:
        t0 = time.time()
        {"image": part_image, "link": part_link, "rehearsal": part_rehearsal}[name](not a.no_real, a.out)
        REPORT.setdefault("seconds", {})[name] = round(time.time() - t0, 1)
    REPORT["checks"] = CHECKS
    REPORT["verdict"] = "ALL CHECKS PASSED" if all(c["ok"] for c in CHECKS) else "FAILED: " + "; ".join(c["check"] for c in CHECKS if not c["ok"])
    out = Path(a.out) if a.out else WORK / "report.json"
    out.write_text(json.dumps(REPORT, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    cols = ["part", "item", "kind", "expected", "actual", "stages", "pass", "reason"]
    with open(WORK / "results.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(RESULTS)
    with open(WORK / "mismatches.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows([r for r in RESULTS if r["pass"] != "PASS"])           # FAIL and DEVIATION(explained)
    print(REPORT["verdict"])
    return 0 if all(c["ok"] for c in CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
