"""Real text-model chain on 127.0.0.1:8080 (client only), SYNTHETIC posts only, hard budget of calls, one at a time. Writes a raw per-call log (model asked, model
returned, HTTP/outcome, latency; no text) and the labels with the model that produced each.
  .venv/bin/python tools/text_chain_e2e.py --out DIR [--budget 40] [--posts 6]"""
import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="dw_textchain_"))
os.environ["DARKWATCH_DATA_DIR"] = str(WORK)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402

from adapters.darkforums.thread_scraper import ThreadData  # noqa: E402
from core import config, db, dedup, leak_analyzer, llm_client  # noqa: E402
from core.model_health import ModelHealth  # noqa: E402

POSTS = [
    ("Customer database - Ramallah telecom", "Leak of 12000 subscribers from a Ramallah company. Fields: name, phone 0599123456, email x@company.ps, city Ramallah, plan."),
    ("قاعدة بيانات عملاء بنك", "تسريب بيانات 5000 عميل من بنك في نابلس: الاسم، رقم الهاتف 0569876543، الايبان PS92PALS000000000400123456780، الرصيد."),
    ("Shop customers dump", "Fresh dump of an online shop in Austin Texas: 80k rows, emails and hashed passwords, card last4. Price 0.1 BTC."),
    ("Mixed - بيانات موظفين / employees", "Employees list with salaries - قائمة الموظفين. Company name unclear, phones 052-1234567 and 054-7654321, city Tel Aviv, some Gaza addresses."),
    ("Hotel booking leak", "Booking records from a hotel group in Dubai: passports, emails, nights, amounts. 30k rows."),
    ("جامعة - بيانات طلاب", "بيانات طلاب جامعة في بيرزيت: الاسم، الرقم الجامعي، البريد student@birzeit.edu.ps، الكلية، المعدل."),
]
CALLS = []
BUDGET = {"n": 0, "max": 40}


class BudgetStop(Exception):
    pass


def counting_transport(base_url, model, messages, max_tokens, timeout):
    if BUDGET["n"] >= BUDGET["max"]:
        raise BudgetStop("real-call budget used up")
    BUDGET["n"] += 1
    t0 = time.time()
    rec = {"n": BUDGET["n"], "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "asked": model}
    try:
        out = llm_client._http_transport(base_url, model, messages, max_tokens, timeout)
        rec.update(returned=out[1], outcome="answered", http=200, reply_chars=len(out[0]))
        return out
    except requests.HTTPError as exc:
        rec.update(returned=None, outcome=f"http_{exc.response.status_code}", http=exc.response.status_code)
        raise
    except Exception as exc:  # noqa: BLE001
        rec.update(returned=None, outcome=type(exc).__name__, http=None)
        raise
    finally:
        rec["latency_s"] = round(time.time() - t0, 2)
        CALLS.append(rec)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--budget", type=int, default=40)
    ap.add_argument("--posts", type=int, default=6)
    a = ap.parse_args()
    os.environ["DARKWATCH_MODEL_LEDGER_DIR"] = str(Path(__file__).resolve().parent.parent / "data")      # real calls count in the repo's ONE ledger (data/model_calls.jsonl)
    os.environ.setdefault("DARKWATCH_MODEL_PURPOSE", "chain test (tools/text_chain_e2e.py)")
    BUDGET["max"] = a.budget
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    listed = requests.get(config.LLM_PROXY_URL.rstrip("/") + "/models", timeout=15).json()
    db.init_db(WORK / "t.db")
    conn = db.connect(WORK / "t.db")
    conn.row_factory = sqlite3.Row
    site = dedup.ensure_site(conn)
    for i, (title, body) in enumerate(POSTS[: a.posts]):
        dedup.store_thread(conn, site, ThreadData(f"s-{i}", str(i), f"http://127.0.0.1:8765/Thread-{i}", title, body_text=body))
    health = ModelHealth(WORK / "h.db")
    real_call = lambda model, messages, max_tokens, sensitive=True, **kw: llm_client.call_llm(model, messages, max_tokens, sensitive=sensitive, transport=counting_transport, health=health, **kw)  # noqa: E731
    t0 = time.time()
    res = leak_analyzer.run_preliminary(conn, call=real_call)
    labels = [dict(r) for r in conn.execute("SELECT leak_id, geo_classification, palestine_confidence, model_used, needs_reanalysis, pass_type FROM leak_analysis ORDER BY id")]
    rep = {"models_listed_by_8080": listed, "chain": list(config.llm_text_chain()), "calls": CALLS, "budget": a.budget, "calls_used": BUDGET["n"], "seconds": round(time.time() - t0, 1),
           "batch": {"analyzed": res.analyzed, "failed": res.failed, "unavailable": res.unavailable, "stopped": res.stopped_reason}, "labels": labels,
           "health": [dict(r) for r in sqlite3.connect(WORK / "h.db").execute("SELECT model, status, consecutive_failures, last_error FROM model_health").fetchall()] if False else None,
           "pending_leaks": conn.execute("SELECT COUNT(*) FROM leaks WHERE hidden_content_status = 'pending'").fetchone()[0], "degraded": len(leak_analyzer.degraded_rows(conn))}
    (out / "text_chain_real_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    with open(out / "text_chain_real_calls.jsonl", "w", encoding="utf-8") as fh:
        for c in CALLS:
            fh.write(json.dumps(c) + "\n")
    print(json.dumps({k: rep[k] for k in ("chain", "calls_used", "seconds", "batch", "labels", "pending_leaks", "degraded")}, ensure_ascii=False, indent=1, default=str))
    for c in CALLS:
        print(c)


if __name__ == "__main__":
    main()
