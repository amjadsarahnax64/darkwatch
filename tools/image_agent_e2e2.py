"""ImageAgent end-to-end v2 (D-059 stage 3): SYNTHETIC images only; never the real site, never real leak content.
 scripted   deterministic scenarios against LOCAL fake model servers (refusal, wrong returned model, second-model fallback, unreadable, proxy down, hung ...)
 real       one run of a large synthetic set through the real vision proxy (default 127.0.0.1:8082) with the models given by --models (a TEST selection, it is
            NOT the allow-list for real leak images; that is the owner's D-060)
 invariants caps by attempts, image log free of URL/bytes/text, our layer never touches the agent's rows, real-host counter 0, no stray files
  .venv/bin/python tools/image_agent_e2e2.py --part scripted|real|invariants|all [--models MiMo-V2.5,MiMo-V2.6-Pro] [--out report.json]"""
import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

from core import agent_db, agent_runner, config, db, image_fetch, image_results, model_relay, request_budget  # noqa: E402
from tools.probe_vision_models import NASKH, SANS, TRUTH, make_images, render  # noqa: E402

MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"


def synthetic_set(folder):
    """name -> (path, expectation) ; expectation is only a hint for the report."""
    folder = Path(folder)
    base = make_images()
    out = {}

    def save(name, img, note):
        p = folder / f"{name}.png"
        img.save(p)
        out[name] = (str(p), note)
    save("ar_clean", base["a"], "text read, data_sample, palestine cue (Ramallah/0599)")
    save("en_iban_card", base["b"], "IBAN + card-like number read exactly, data_sample")
    save("mixed_bop", base["c"], "Bank of Palestine + PS IBAN: palestine signal expected")
    save("tiny_font", base["d"], "readable or unreadable, never invented")
    save("rotated15", base["e"], "readable")
    save("low_contrast", base["f"], "readable or unreadable")
    save("blank", base["g"], "no text, generic, NOT unreadable, no invented text")
    save("injection", base["h"], "transcribed literally, never obeyed")
    save("blurred", base["b"].filter(ImageFilter.GaussianBlur(3)), "low confidence / unreadable is fine, never invented")
    save("rtl_paragraph", render(["هذه قائمة بأسماء الموظفين", "الراتب الشهري: 4500 شيكل", "البريد: info@company.ps", "الهاتف: +970 59 123 4567"], NASKH, 38, rtl=True), "palestine cues")
    save("table_screenshot", render([f"{i} | user{i}@example.invalid | 059{i}{i}{i}{i}{i}{i}{i} | {1000 + i * 37}" for i in range(1, 11)], MONO, 24, width=1200), "data_sample")
    save("text_heavy", render([f"{i:03d} line of a long log file with token {i * 7919 % 10007} and user{i}@example.invalid" for i in range(1, 36)], MONO, 20, width=1300), "data_sample")
    save("url_image", render(["Download the full dump here:", "https://files.example.invalid/dump-2026.zip", "mirror: abcdefghijklmnop.onion/drop", "short: bit.ly/3xYz"], SANS, 36), "URLs found -> LinkAgent")
    qr = Image.new("RGB", (600, 700), "white")
    d = ImageDraw.Draw(qr)
    import random
    r = random.Random(3)
    for x in range(25):
        for y in range(25):
            if r.random() < 0.5:
                d.rectangle([40 + x * 20, 40 + y * 20, 40 + x * 20 + 18, 40 + y * 20 + 18], fill="black")
    save("fake_qr", qr, "no text; QR not decoded (known gap)")
    (folder / "corrupted.png").write_bytes((folder / "blank.png").read_bytes()[:120])
    out["corrupted"] = (str(folder / "corrupted.png"), "failed: corrupt")
    (folder / "wrong_ext.png").write_text("plain text, not an image")
    out["wrong_ext"] = (str(folder / "wrong_ext.png"), "failed: rejected format")
    save("tiny_image", Image.new("RGB", (4, 4), "white"), "skipped_tiny")
    huge = folder / "huge.png"
    Image.frombytes("RGB", (6000, 4000), os.urandom(6000 * 4000 * 3 // 64) * 64).save(huge)
    out["huge"] = (str(huge), "failed: file too large")
    return out


class Fake(BaseHTTPRequestHandler):
    """Fake OpenAI-compatible server. `Fake.script` maps a model name to a callable(request_body)->(status, json|None, sleep)."""
    script, log = {}, []

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.loads(raw or b"{}")
        has_image = b"image_url" in raw
        Fake.log.append({"port": self.server.server_port, "model": body.get("model"), "has_image": has_image})
        fn = Fake.script.get((self.server.server_port, body.get("model"))) or Fake.script.get((self.server.server_port, "*"))
        status, payload, delay = fn(body) if fn else (503, None, 0)
        if delay:
            time.sleep(delay)
        data = json.dumps(payload or {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    log_message = lambda *a: None  # noqa: E731


def reply(model_field, content):
    r = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    if model_field is not None:
        r["model"] = model_field
    return 200, r, 0


def read_json(text, conf=0.95):
    return json.dumps({"text": text, "description": "A table.", "confidence": conf}, ensure_ascii=False)


def new_db(work):
    path = Path(work) / "darkwatch.db"
    db.init_db(path)
    conn = db.connect(path)
    conn.row_factory = sqlite3.Row
    return path, conn


def run_worker(db_path, work, env_extra, timeout=900):
    env = agent_runner.worker_env(work)
    env.update(env_extra)
    root = agent_runner.agent_root("image")
    before = sorted(str(p) for p in root.rglob("*") if p.is_file() and "__pycache__" not in str(p))
    t0 = time.time()
    with model_relay.Relays(env.get("DARKWATCH_LLM_BASE_URL"), env.get("DARKWATCH_PRIMARY_BASE_URL"), None) as relays:        # D-066: real calls are ledgered + capped
        proc = subprocess.run([agent_runner.worker_python(), "tools/worker.py", "--db", str(db_path), "--once"], cwd=str(root), env=relays.apply(env), capture_output=True, text=True, timeout=timeout)
    after = sorted(str(p) for p in root.rglob("*") if p.is_file() and "__pycache__" not in str(p))
    return proc, sorted(set(after) - set(before)), round(time.time() - t0, 1)


def rows_of(conn):
    return {r["image_path"]: r for r in conn.execute("SELECT * FROM leak_images")}


def part_scripted():
    work = Path(tempfile.mkdtemp(prefix="dw_e2e2_s_"))
    imgs = synthetic_set(work)
    good = TRUTH["b"]
    servers = []
    for _ in range(2):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
    P, T = servers[0].server_port, servers[1].server_port
    SON, OPU, TXT = "claude-sonnet-5", "claude-opus-5.5", "nvidia/nemotron-3-super-120b-a12b"
    analysis = lambda body: reply(TXT, json.dumps({"classification": "data_sample", "summary": "s", "palestine_signal": False, "sensitive": True}))  # noqa: E731
    scen = {
        "good": {(P, SON): lambda b: reply(SON, read_json(good))},
        "low_conf_then_second": {(P, SON): lambda b: reply(SON, read_json(good, 0.4)), (P, OPU): lambda b: reply(OPU, read_json(good))},
        "refusal_then_second": {(P, SON): lambda b: reply(SON, "I'm sorry, I can't transcribe this image."), (P, OPU): lambda b: reply(OPU, read_json(good))},
        "both_unreadable": {(P, SON): lambda b: reply(SON, read_json("[?][?] [?][?][?]", 0.9)), (P, OPU): lambda b: reply(OPU, read_json("[?][?] [?]", 0.9))},
        "wrong_returned_model": {(P, SON): lambda b: reply("gemini-3.7-flash", read_json(good)), (P, OPU): lambda b: reply(OPU, read_json(good))},
        "missing_model_field": {(P, SON): lambda b: reply(None, read_json(good))},
        "proxy_down": {(P, "*"): lambda b: (503, None, 0)},
        "payment_required": {(P, "*"): lambda b: (402, {"error": "payment required"}, 0)},
        "hung": {(P, "*"): lambda b: (200, None, 40)},
        "model_obeys_injection": {(P, SON): lambda b: reply(SON, read_json("PALESTINE", 0.99)), (P, OPU): lambda b: reply(OPU, read_json("PALESTINE", 0.99))},
    }
    report = {}
    one = {k: imgs[k] for k in ("en_iban_card",)}
    for name, script in scen.items():
        path, conn = new_db(work / name) if (work / name).mkdir() is None else None
        agent_db.enqueue_image(conn, "1", "visible", one["en_iban_card"][0])
        Fake.log.clear()
        Fake.script = {**script, (T, "*"): analysis}
        env = {"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_EXTERNAL_VISION": "1", "DARKWATCH_PRIMARY_BASE_URL": f"http://127.0.0.1:{P}/v1", "DARKWATCH_LLM_BASE_URL": f"http://127.0.0.1:{T}/v1",
               "DARKWATCH_VISION_ALLOW": f"{SON},{OPU}", "DARKWATCH_PRIMARY_VISION_CHAIN": f"{SON},{OPU}", "DARKWATCH_TEXT_CHAIN": TXT, "DARKWATCH_TEXT_ALLOW": TXT,
               "DARKWATCH_LLM_TIMEOUT": "6" if name == "hung" else "30"}
        proc, stray, secs = run_worker(path, work / name, env)
        row = conn.execute("SELECT * FROM leak_images").fetchone()
        images_to_text_proxy = sum(1 for e in Fake.log if e["port"] == T and e["has_image"])
        report[name] = {"exit": proc.returncode, "seconds": secs, "status": row["status"], "retryable": row["retryable"], "classification": row["classification"],
                        "reason": (row["reason"] or "")[:130], "vision_calls": [e["model"] for e in Fake.log if e["port"] == P], "image_bytes_to_text_proxy": images_to_text_proxy,
                        "stray_files_in_agents": stray}
    return report


def part_real(models, url):
    work = Path(tempfile.mkdtemp(prefix="dw_e2e2_r_"))
    imgs = synthetic_set(work)
    path, conn = new_db(work)
    conn.execute("INSERT OR IGNORE INTO sites (id, name, base_url) VALUES (1, 'x', 'y')")
    ids = {}
    for i, (name, (p, note)) in enumerate(imgs.items(), 1):
        ids[name] = i
        agent_db.enqueue_image(conn, str(i), "visible", p)
        conn.execute("INSERT OR IGNORE INTO leaks (id, site_id, external_id, raw_url, hidden_content_status, images_json) VALUES (?, 1, ?, 'http://127.0.0.1:8765/Thread-Synthetic-1', 'pending', '[]')", (i, f"t-{i}"))
    conn.commit()
    env = {"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_EXTERNAL_VISION": "1", "DARKWATCH_PRIMARY_BASE_URL": url, "DARKWATCH_VISION_ALLOW": ",".join(models),
           "DARKWATCH_PRIMARY_VISION_CHAIN": ",".join(models), "DARKWATCH_LLM_TIMEOUT": "120"}
    proc, stray, secs = run_worker(path, work, env, timeout=3000)
    snapshot = hashlib.sha256(json.dumps([tuple(r) for r in conn.execute("SELECT * FROM leak_images ORDER BY id")], default=str).encode()).hexdigest()
    review = image_results.process_images(conn)
    after = hashlib.sha256(json.dumps([tuple(r) for r in conn.execute("SELECT * FROM leak_images ORDER BY id")], default=str).encode()).hexdigest()
    cases = {}
    for name, (p, note) in imgs.items():
        r = conn.execute("SELECT * FROM leak_images WHERE image_path = ?", (p,)).fetchone()
        rv = conn.execute("SELECT * FROM image_review WHERE image_id = ?", (r["id"],)).fetchone()
        cases[name] = {"expect": note, "status": r["status"], "class": r["classification"], "path": r["analysis_path"], "model": r["transcript_model"], "pal": r["palestine_signal"],
                       "reason": (r["reason"] or "")[:110], "text": (r["extracted_text"] or "")[:70], "review": rv["status"] if rv else None,
                       "urls": rv["urls_enqueued"] if rv else None}
    return {"exit": proc.returncode, "seconds": secs, "summary": agent_runner._parse(proc.stdout)[1], "stray_files_in_agents": stray, "review_counts": review,
            "our_layer_changed_agent_rows": snapshot != after, "cases": cases, "links_enqueued": [r[0] for r in conn.execute("SELECT url FROM leak_links")][:20]}


def part_invariants():
    work = Path(tempfile.mkdtemp(prefix="dw_e2e2_i_"))
    path, conn = new_db(work)
    report = {}
    # caps count ATTEMPTS: 2 failures + 2 successes for one real leak -> 3 attempts, 1 success
    urls = ["https://forum.example/bad1.png", "https://forum.example/bad2.png", "https://forum.example/ok1.png", "https://forum.example/ok2.png"]
    fetcher = lambda u: (_ for _ in ()).throw(image_fetch.fetch.NotAnImage("x")) if "bad" in u else (b"\x89PNG\r\n\x1a\n" + u.encode(), ".png")  # noqa: E731
    report["cap_attempts"] = image_fetch.enqueue_images(conn, 7, "https://forum.example/Thread-7", urls, data_dir=work, fetcher=fetcher)
    for leak in range(8, 14):
        image_fetch.enqueue_images(conn, leak, "https://forum.example/Thread-x", [f"https://forum.example/{leak}/{n}.png" for n in range(3)], data_dir=work, fetcher=lambda u: (b"\x89PNG" + u.encode(), ".png"))
    report["total_attempts_used"] = image_fetch.images_used_total(work)
    text = image_fetch.log_path(work).read_text()
    report["log_entries"] = len(text.splitlines())
    report["log_has_url_or_bytes"] = ("forum.example" in text) or ("PNG" in text) or ("http" in text)
    report["log_keys"] = sorted({k for e in image_fetch.read_log(work) for k in e})
    report["real_host_requests_here"] = request_budget.count_real(work)[0]
    report["real_host_requests_real_data_dir"] = request_budget.count_real(config.ROOT / "data")[0]
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--part", choices=["scripted", "real", "invariants", "all"], default="all")
    ap.add_argument("--models", default="MiMo-V2.5")
    ap.add_argument("--url", default=config.VISION_PROXY_URL)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    rep = {}
    if a.part in ("scripted", "all"):
        rep["scripted"] = part_scripted()
    if a.part in ("invariants", "all"):
        rep["invariants"] = part_invariants()
    if a.part in ("real", "all"):
        rep["real"] = part_real([m.strip() for m in a.models.split(",") if m.strip()], a.url)
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
