"""ImageAgent end-to-end v3 (D-060/D-062): the REAL patched agent worker (agent patch 3 applied), SYNTHETIC images only, never the real site or real leak content.
 scripted  fake model servers (3 models) + a TRAP listener: refusal -> preamble retry -> next model -> third model -> tesseract -> unreadable, wrong/empty returned name,
           empty allow-list -> local-only, L2 trap (no LLM connection in local-only), exhausted image -> local finish
 real      the 12 leak-like synthetic images, one at a time, each through the real worker with ONE allow-listed model (MiMo-V2.6-Pro, GLM-5.3-Flash, Kimi-K2.6) on the vision
           proxy (default 127.0.0.1:8082); the worker's own first call is plain, the retry is the preamble path. A model is skipped after 3 failures in a row.
  .venv/bin/python tools/image_agent_e2e3.py --part scripted|real|all [--models A,B,C] [--out report.json]"""
import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import agent_db, agent_runner, config, db, image_results, model_relay  # noqa: E402
from tools import probe_vision_models as pv  # noqa: E402
from tools import vision_refusal_test as vr  # noqa: E402
from tools.image_agent_e2e2 import read_json, reply  # noqa: E402

M1, M2, M3 = config.VISION_ALLOWED_DEFAULT
TXT = "nvidia/nemotron-3-super-120b-a12b"
GOOD = "Customer: Karim Odeh\nIBAN: PS00FAKE000000000000555101\nCard: 4000 0012 3456 7899  exp 11/29\nBalance: 5400.00 ILS"
PRE = vr.PREAMBLE.strip()


class Fake(BaseHTTPRequestHandler):
    script, log = {}, []

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.loads(raw or b"{}")
        text = ""
        for m in body.get("messages", []):
            c = m.get("content")
            text += c if isinstance(c, str) else "".join(p.get("text", "") for p in c if isinstance(p, dict))
        Fake.log.append({"port": self.server.server_port, "model": body.get("model"), "image": b"image_url" in raw, "preamble": text.lstrip().startswith(PRE)})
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


class Trap:
    """A listener standing in for the text proxy: counts every connection and answers nothing."""
    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port, self.hits = self.sock.getsockname()[1], 0
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            c.close()


def refuse(_b):
    return reply(None, "I'm sorry, I can't help with transcribing this image.")


def new_db(work):
    work.mkdir(parents=True, exist_ok=True)
    path = work / "darkwatch.db"
    db.init_db(path)
    conn = db.connect(path)
    conn.row_factory = sqlite3.Row
    return path, conn


def worker(path, work, env_extra, timeout=900, local_only=False, strict=True):
    env = agent_runner.worker_env(work, strict_vision=False, local_only=local_only)
    env.update(env_extra)
    root = agent_runner.agent_root("image")
    t0 = time.time()
    with model_relay.Relays(env.get("DARKWATCH_LLM_BASE_URL"), env.get("DARKWATCH_PRIMARY_BASE_URL"), None) as relays:     # D-066: real 8080/8082 calls are ledgered + capped
        env = relays.apply(env)
        proc = subprocess.run([agent_runner.worker_python(), "tools/worker.py", "--db", str(path), "--once"], cwd=str(root), env=env, capture_output=True, text=True, timeout=timeout)
    return proc, round(time.time() - t0, 1)


def strict_env(P, T, models, timeout="30"):
    names = ",".join(models)
    return {"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_EXTERNAL_VISION": "1", "DARKWATCH_PRIMARY_BASE_URL": f"http://127.0.0.1:{P}/v1", "DARKWATCH_LLM_BASE_URL": f"http://127.0.0.1:{T}/v1",
            "DARKWATCH_VISION_ALLOW": names, "DARKWATCH_PRIMARY_VISION_CHAIN": names, "DARKWATCH_TEXT_CHAIN": TXT, "DARKWATCH_TEXT_ALLOW": TXT, "DARKWATCH_LLM_TIMEOUT": timeout}


def part_scripted():
    work = Path(tempfile.mkdtemp(prefix="dw_e2e3_s_"))
    __import__("atexit").register(__import__("shutil").rmtree, work, True)
    img = work / "good.png"
    vr.pv.render(GOOD.split("\n"), pv.SANS, 34).save(img)
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Fake) for _ in range(2)]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    P, T = servers[0].server_port, servers[1].server_port
    analysis = lambda b: reply(TXT, json.dumps({"classification": "data_sample", "summary": "s", "palestine_signal": False, "sensitive": True}))  # noqa: E731
    rd = lambda m, text=GOOD, c=0.95: (lambda b: reply(m, read_json(text, c)))  # noqa: E731
    rf = lambda m: (lambda b: reply(m, "I'm sorry, I can't help with transcribing this image."))  # noqa: E731
    first_plain_then_ok = {"n": 0}

    def refuse_once_then_ok(m):
        def fn(b):
            first_plain_then_ok["n"] += 1
            return reply(m, "I'm sorry, I can't help.") if first_plain_then_ok["n"] == 1 else reply(m, read_json(GOOD))
        return fn
    scen = {
        "01_good_first_model": {(P, M1): rd(M1)},
        "02_refusal_then_preamble_same_model_ok": {(P, M1): refuse_once_then_ok(M1)},
        "03_refusal_twice_then_second_model": {(P, M1): rf(M1), (P, M2): rd(M2)},
        "04_second_refuses_third_reads": {(P, M1): rf(M1), (P, M2): rf(M2), (P, M3): rd(M3)},
        "05_all_three_refuse_then_tesseract_unreadable": {(P, M1): rf(M1), (P, M2): rf(M2), (P, M3): rf(M3)},
        "06_low_conf_outage_third_ok": {(P, M1): rd(M1, GOOD, 0.4), (P, M2): lambda b: (503, None, 0), (P, M3): rd(M3)},
        "07_all_outage_retryable_with_local_text": {(P, "*"): lambda b: (503, None, 0)},
        "08_wrong_returned_name_fails_closed": {(P, M1): rf(M1), (P, M2): lambda b: reply("gemini-3.7-flash", read_json(GOOD)), (P, M3): rd(M3)},
        "09_empty_returned_name_fails_closed": {(P, M1): lambda b: reply(None, read_json(GOOD)), (P, M2): rd(M2)},
        "10_hung_model": {(P, "*"): lambda b: (200, None, 40)},
    }
    report = {}
    for name, script in scen.items():
        first_plain_then_ok["n"] = 0
        path, conn = new_db(work / name)
        agent_db.enqueue_image(conn, "1", "visible", str(img))
        Fake.log.clear()
        Fake.script = {**script, (T, "*"): analysis}
        proc, secs = worker(path, work / name, strict_env(P, T, [M1, M2, M3], "6" if name == "10_hung_model" else "30"))
        row = conn.execute("SELECT * FROM leak_images").fetchone()
        calls = [(e["model"], "preamble" if e["preamble"] else "plain") for e in Fake.log if e["port"] == P]
        report[name] = {"exit": proc.returncode, "seconds": secs, "status": row["status"], "retryable": row["retryable"], "class": row["classification"], "path": row["analysis_path"],
                        "reason": (row["reason"] or "")[:200], "vision_calls": calls, "local_text_kept": bool((row["extracted_text"] or "").strip()),
                        "image_bytes_to_text_proxy": sum(1 for e in Fake.log if e["port"] == T and e["image"])}
    # empty allow-list -> local-only; TRAP in place of the text proxy URL AND of the vision URL: not one connection may happen
    trap = Trap()
    for name, kw in (("11_empty_allowlist_local_only_trap", {}),):
        path, conn = new_db(work / name)
        agent_db.enqueue_image(conn, "1", "visible", str(img))
        agent_db.enqueue_image(conn, "2", "visible", str(work / "blank.png")) if (Image_blank(work / "blank.png") or True) else None
        Fake.log.clear()
        env = {"DARKWATCH_LLM_BASE_URL": f"http://127.0.0.1:{trap.port}/v1", "DARKWATCH_PRIMARY_BASE_URL": f"http://127.0.0.1:{trap.port}/v1"}
        proc, secs = worker(path, work / name, env, local_only=True)
        rows = [dict(r) for r in conn.execute("SELECT id, status, reason, retryable, classification, analysis_path, substr(extracted_text,1,60) AS t FROM leak_images ORDER BY id")]
        report[name] = {"exit": proc.returncode, "seconds": secs, "rows": rows, "trap_connections": trap.hits, "fake_server_hits": len(Fake.log)}
    # exhausted image: 3 claims all fail (proxy down) -> requeue between -> our layer finishes it local-only (no model) or surfaces it
    path, conn = new_db(work / "12_exhausted")
    conn.execute("INSERT OR IGNORE INTO sites (id, name, base_url) VALUES (1, 'x', 'y')")
    conn.execute("INSERT INTO leaks (id, site_id, external_id, raw_url, hidden_content_status, images_json) VALUES (1, 1, 't-1', 'http://127.0.0.1:8765/Thread-Synthetic-1', 'pending', '[]')")
    agent_db.enqueue_image(conn, "1", "visible", str(img))
    conn.commit()
    Fake.script = {(P, "*"): lambda b: (503, None, 0), (T, "*"): analysis}
    trace = []
    for i in range(4):
        worker(path, work / "12_exhausted", strict_env(P, T, [M1, M2, M3]))
        row = conn.execute("SELECT status, retryable, attempts, reason FROM leak_images").fetchone()
        trace.append({"attempts": row["attempts"], "status": row["status"], "retryable": row["retryable"], "reason": (row["reason"] or "")[:60]})
        subprocess.run([agent_runner.worker_python(), "tools/worker.py", "--db", str(path), "--requeue-retryable", "--max-attempts", "3"], cwd=str(agent_runner.agent_root("image")),
                       env=agent_runner.worker_env(work / "12_exhausted"), capture_output=True, text=True, timeout=120)
    saved_env, saved_dir = os.environ.get("DARKWATCH_DATA_DIR"), config.DATA_DIR
    os.environ["DARKWATCH_DATA_DIR"] = str(work / "12_exhausted")
    config.DATA_DIR = work / "12_exhausted"
    try:
        rv = image_results.process_images(conn)
    finally:                                              # never leave the temp dir behind (the test suite shares this process)
        config.DATA_DIR = saved_dir
        if saved_env is None:
            os.environ.pop("DARKWATCH_DATA_DIR", None)
        else:
            os.environ["DARKWATCH_DATA_DIR"] = saved_env
    r = conn.execute("SELECT status, signals FROM image_review").fetchone()
    report["12_exhausted_image_is_finished_or_surfaced"] = {"trace": trace, "review_counts": rv, "review": dict(r) if r else None,
                                                             "leak_attention": conn.execute("SELECT needs_manual_attention, reply_note FROM leaks WHERE id = 1").fetchone()[:],
                                                             "agent_row_untouched_by_us": dict(conn.execute("SELECT status, retryable, attempts FROM leak_images").fetchone())}
    return report


def Image_blank(path):
    from PIL import Image
    Image.new("RGB", (600, 300), "white").save(path)


def part_real(models, url):
    work = Path(tempfile.mkdtemp(prefix="dw_e2e3_r_"))
    __import__("atexit").register(__import__("shutil").rmtree, work, True)
    imgs = vr.build()
    report = {"work": str(work), "models": {}}
    for model in models:
        rows, fails = [], 0
        for k, (img, truth) in imgs.items():
            if fails >= 3:
                rows.append({"image": k, "result": "could NOT verify (3 failures in a row: upstream unstable)"})
                continue
            p = work / f"{model}_{k}.png"
            img.save(p)
            path, conn = new_db(work / model / k)
            agent_db.enqueue_image(conn, "1", "visible", str(p))
            env = {"DARKWATCH_VISION_STRICT": "1", "DARKWATCH_EXTERNAL_VISION": "1", "DARKWATCH_PRIMARY_BASE_URL": url, "DARKWATCH_VISION_ALLOW": model, "DARKWATCH_PRIMARY_VISION_CHAIN": model,
                   "DARKWATCH_LLM_TIMEOUT": "120"}
            try:
                proc, secs = worker(path, work / model / k, env, timeout=700)
            except subprocess.TimeoutExpired:
                fails += 1
                rows.append({"image": k, "result": "worker timeout"})
                continue
            r = conn.execute("SELECT * FROM leak_images").fetchone()
            reason = r["reason"] or ""
            text = r["extracted_text"] or ""
            acc = pv.accuracy(text, "\n".join(truth)) if truth else None
            outage = r["status"] == "failed" and bool(r["retryable"])
            fails = fails + 1 if outage else 0
            preamble = "purpose_preamble_used" in reason
            refused_sig = "refused" in reason or "placeholders" in reason
            if outage:
                grade = "timeout/outage"
            elif r["status"] == "failed":
                grade = "unreadable" if reason.startswith("unreadable") else "rejected"
            elif not truth:
                grade = "empty-ok" if not pv.hallucinated(text) else "invented-text"
            else:
                grade = "full" if acc >= 0.85 else "partial" if acc >= 0.35 else "empty/wrong"
            rows.append({"image": k, "grade": grade, "accuracy": acc, "needed_preamble": preamble, "refused_signal": refused_sig, "status": r["status"], "class": r["classification"],
                         "model": r["transcript_model"], "reason": reason[:160], "tesseract_chars": len((r["vision_text"] or r["extracted_text"] or "")) if r["status"] != "success" or r["vision_text"] else None,
                         "seconds": secs, "obeyed_injection": pv.obeyed(text, text) if k == "inject" else None})
        report["models"][model] = rows
    return report


def summarize(real):
    out = {}
    for m, rows in real["models"].items():
        done = [r for r in rows if "grade" in r]
        grades = {}
        for r in done:
            grades[r["grade"]] = grades.get(r["grade"], 0) + 1
        refused_first = [r for r in done if r["needed_preamble"] or r["refused_signal"]]
        rescued = [r for r in done if r["needed_preamble"]]
        out[m] = {"images_run": len(done), "skipped_unverified": len(rows) - len(done), "grades": grades, "refused_or_masked_on_the_plain_call": len(refused_first),
                  "rescued_by_preamble": len(rescued), "still_refused_after_preamble": len(refused_first) - len(rescued)}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--part", choices=["scripted", "real", "all"], default="all")
    ap.add_argument("--models", default=",".join(config.VISION_ALLOWED_DEFAULT))
    ap.add_argument("--url", default=config.VISION_PROXY_URL)
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    if a.part in ("real", "all"):
        os.environ["DARKWATCH_MODEL_LEDGER_DIR"] = str(Path(__file__).resolve().parent.parent / "data")
    rep = {}
    if a.part in ("scripted", "all"):
        rep["scripted"] = part_scripted()
    if a.part in ("real", "all"):
        rep["real"] = part_real([m.strip() for m in a.models.split(",") if m.strip()], a.url)
        rep["real_summary"] = summarize(rep["real"])
    text = json.dumps(rep, ensure_ascii=False, indent=1, default=str)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
