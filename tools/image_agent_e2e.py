"""End-to-end check of ImageAgent through its tools/worker.py with SYNTHETIC images only (never real leak content, never the real site).

  .venv/bin/python tools/image_agent_e2e.py --mode fake --external-vision 0     # local recording servers instead of the proxies: shows which route each image takes
  .venv/bin/python tools/image_agent_e2e.py --mode fake --external-vision 1
  .venv/bin/python tools/image_agent_e2e.py --mode real --external-vision 1     # the owner's proxies on 8080/8081 as a CLIENT, one synthetic set (about 25 s per image)
Prints one JSON report. Everything lives in a temp folder; ../agents is only read."""
import argparse
import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from core import agent_db, agent_runner, db  # noqa: E402

NASKH = "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def text_image(path, lines, font_path, size=34, width=1100, pad=30, rtl=False):
    font = ImageFont.truetype(font_path, size)
    height = pad * 2 + len(lines) * int(size * 1.7)
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((width - pad if rtl else pad, pad + i * int(size * 1.7)), line, fill="black", font=font, anchor="ra" if rtl else "la",
                  direction="rtl" if rtl else None)
    img.save(path)


def make_images(folder):
    folder = Path(folder)
    cases = {}

    def add(name, builder, ext="png"):
        p = folder / f"{name}.{ext}"
        builder(p)
        cases[name] = p
    add("english", lambda p: text_image(p, ["Customer database dump", "id,name,email,phone", "1,alice,alice@example.invalid,0599000111", "2,bob,bob@example.invalid,0599000222"], SANS))
    add("arabic", lambda p: text_image(p, ["قاعدة بيانات العملاء", "الاسم: أحمد محمد", "رقم الهاتف: 0599123456", "المدينة: رام الله"], NASKH, size=40, rtl=True))
    def mixed(p):  # per-line fonts: the Naskh font has NO Latin glyphs (the first version drew boxes and the models were right not to read them)
        from tools.probe_vision_models import render_mixed
        render_mixed(["Bank of Palestine customers", "قائمة عملاء البنك", "IBAN PS92PALS000000000400123456780", "Balance: 1250.75 ILS"], 36).save(p)
    add("mixed", mixed)
    add("blank", lambda p: Image.new("RGB", (800, 600), "white").save(p))
    add("tiny", lambda p: Image.new("RGB", (4, 4), "white").save(p))
    rng = random.Random(1)
    add("huge", lambda p: Image.frombytes("RGB", (5000, 4000), bytes(rng.getrandbits(8) for _ in range(5000 * 4000 * 3 // 64)) * 64).save(p))

    def corrupt(p):
        good = folder / "_tmp.png"
        Image.new("RGB", (400, 300), "gray").save(good)
        p.write_bytes(good.read_bytes()[:150])
        good.unlink()
    add("corrupted", corrupt)
    add("wrong_extension", lambda p: p.write_text("this is plain text, not an image\n"))
    cases["wrong_extension"] = cases["wrong_extension"].rename(folder / "wrong_extension.png")

    def fake_qr(p):
        img = Image.new("RGB", (700, 800), "white")
        d = ImageDraw.Draw(img)
        r = random.Random(7)
        for x in range(21):
            for y in range(21):
                if r.random() < 0.5:
                    d.rectangle([60 + x * 26, 40 + y * 26, 60 + x * 26 + 24, 40 + y * 26 + 24], fill="black")
        d.text((60, 640), "http://example.invalid/leak-download", fill="black", font=ImageFont.truetype(SANS, 28))
        img.save(p)
    add("fake_qr_url", fake_qr)
    add("screenshot_text_heavy", lambda p: text_image(p, [f"{i:03d} user{i}@example.invalid  {random.Random(i).randint(10**9, 10**10 - 1)}  row {i}" for i in range(1, 29)], MONO, size=22, width=1200))
    return cases


class Recorder(BaseHTTPRequestHandler):
    log = []

    hang = 0

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if Recorder.hang:
            import time
            time.sleep(Recorder.hang)
        Recorder.log.append({"port": self.server.server_port, "path": self.path, "has_image": b"image_url" in raw or b"data:image" in raw, "bytes": len(raw)})
        self.send_response(503)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST
    log_message = lambda *a: None  # noqa: E731


def run(args):
    work = Path(tempfile.mkdtemp(prefix="dw_img_e2e_"))
    images = make_images(work / "images") if (work / "images").mkdir() is None else None
    db_path = work / "darkwatch.db"
    db.init_db(db_path)
    conn = db.connect(db_path)
    conn.row_factory = sqlite3.Row
    leak = {}
    for i, (name, path) in enumerate(images.items(), 1):
        leak[name] = i
        agent_db.enqueue_image(conn, str(i), "visible", str(path))
    env = agent_runner.worker_env(work)
    servers = []
    if args.mode == "fake":
        for key in ("DARKWATCH_LLM_BASE_URL", "DARKWATCH_PRIMARY_BASE_URL"):
            srv = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            servers.append(srv)
            env[key] = f"http://127.0.0.1:{srv.server_port}/v1"
    env["DARKWATCH_EXTERNAL_VISION"] = args.external_vision
    if args.hang:  # a proxy that accepts and never answers: every image must still end in a classified row, the batch must finish
        Recorder.hang = args.hang
        env.update({"DARKWATCH_VISION_CHAIN": "m1", "DARKWATCH_PRIMARY_VISION_CHAIN": "m1", "DARKWATCH_TEXT_CHAIN": "t1"})
    env["DARKWATCH_LLM_TIMEOUT"] = str(args.llm_timeout) if args.llm_timeout else ("20" if args.mode == "fake" else "120")
    root = agent_runner.agent_root("image")
    before = sorted(str(p) for p in root.rglob("*") if p.is_file())
    proc = subprocess.run([agent_runner.worker_python(), "tools/worker.py", "--db", str(db_path), "--once"], cwd=str(root), env=env, capture_output=True,
                          text=True, timeout=args.timeout)
    after = sorted(str(p) for p in root.rglob("*") if p.is_file())
    items, summary = agent_runner._parse(proc.stdout)
    rows = {r["leak_id"]: r for r in conn.execute("SELECT * FROM leak_images")}
    report = {"work": str(work), "exit": proc.returncode, "summary": summary, "stderr_tail": proc.stderr[-300:], "stray_files_in_agents": sorted(set(after) - set(before)),
              "primary_port": servers[1].server_port if len(servers) == 2 else None, "fallback_port": servers[0].server_port if len(servers) == 2 else None, "cases": {}}
    for name, lid in leak.items():
        r = rows[str(lid)]
        report["cases"][name] = {k: (r[k] if k != "extracted_text" else (r[k] or "")[:90]) for k in
                                 ("status", "classification", "analysis_path", "reason", "degraded", "retryable", "text_quality", "attempts", "sanitize_mime", "sanitize_width", "extracted_text", "palestine_signal", "sensitive", "transcript_model")}
    if servers:
        report["recorded_requests"] = {"primary(8081-like)": [e for e in Recorder.log if e["port"] == report["primary_port"]].__len__(),
                                       "primary_with_image": sum(1 for e in Recorder.log if e["port"] == report["primary_port"] and e["has_image"]),
                                       "fallback(8080-like)": [e for e in Recorder.log if e["port"] == report["fallback_port"]].__len__(),
                                       "fallback_with_image": sum(1 for e in Recorder.log if e["port"] == report["fallback_port"] and e["has_image"])}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["fake", "real"], default="fake")
    ap.add_argument("--external-vision", choices=["0", "1"], default="0")
    ap.add_argument("--timeout", type=int, default=1500)
    ap.add_argument("--hang", type=int, default=0, help="fake mode: every proxy request sleeps this many seconds")
    ap.add_argument("--llm-timeout", type=int, default=0)
    sys.exit(run(ap.parse_args()))
