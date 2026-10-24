"""ONE real call to each text model of the chain on 8080 (synthetic prompt), through the model-call ledger (data/model_calls.jsonl), to see whether each answers and WHICH NAME comes back.
A returned name that differs from the asked name is REPORTED (never added to any allow-list). Client only.
  .venv/bin/python tools/text_model_probe.py [--models a,b,c,d]"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402

from core import config, llm_client, model_health, model_ledger  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--health-db", help="database whose model_health table records the outcomes (default: the main database)")
    ap.add_argument("--models", default=",".join(config.LLM_ACTIVE_CHAIN_DEFAULT))
    a = ap.parse_args(argv)
    health = model_health.ModelHealth(a.health_db)
    print(f"model_health is recorded in: {a.health_db or 'the MAIN database (a 429 here puts the production model into its short cooldown; use --health-db to record elsewhere)'}", flush=True)       # D-094: every outcome is recorded in model_health too (before, only the ledger knew)
    os.environ.setdefault("DARKWATCH_MODEL_PURPOSE", "model probe (tools/text_model_probe.py)")
    rows = []
    for model in [m.strip() for m in a.models.split(",") if m.strip()]:
        t0 = time.time()
        row = {"asked": model}
        try:
            text, returned = llm_client._http_transport(config.LLM_PROXY_URL, model, [{"role": "user", "content": "Reply with the single word: pong"}], 50, 90)
            row.update(http=200, returned=returned, reply_chars=len(text or ""), same_name=(returned == model))
            health.record_success(model)
        except requests.HTTPError as exc:
            row.update(http=exc.response.status_code, returned=None, same_name=None)
            health.record_failure(model, llm_client._classify(exc), f"HTTP {exc.response.status_code}")
        except model_ledger.ModelCallCapReached as exc:
            row.update(http="cap", returned=None, same_name=None, note=str(exc)[:120])
        except llm_client.EmptyReply as exc:        # HTTP 200 but no usable content: the returned name is still in the ledger result line
            row.update(http="200 (empty content)", returned=None, same_name=None, note=str(exc))
            health.record_failure(model, "empty", "empty_reply")
        except Exception as exc:  # noqa: BLE001
            row.update(http=type(exc).__name__, returned=None, same_name=None)
            health.record_failure(model, llm_client._classify(exc) if isinstance(exc, requests.RequestException) else "other", type(exc).__name__)
        row["latency_s"] = round(time.time() - t0, 2)
        rows.append(row)
        print(json.dumps(row), flush=True)
    diff = [r for r in rows if r.get("returned") and not r["same_name"]]
    print("NAME MISMATCH (reported, allow-list NOT widened):" if diff else "no name mismatch among the answered calls", diff or "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
