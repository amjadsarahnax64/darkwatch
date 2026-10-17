"""One minimal chat call per model through the proxy (client only). Prints a table; always exits 0.

usage: tools/test_models.py [--models a,b,c]   (default: the configured text chain + the vl model)
"""
import argparse
import os
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config  # noqa: E402

VL_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"


def probe(model, base_url=None, timeout=120):
    """Returns (http_status_or_None, seconds, ok, note)."""
    url = (base_url or config.LLM_PROXY_URL).rstrip("/") + "/chat/completions"
    started = time.time()
    try:
        resp = requests.post(url, json={"model": model, "max_tokens": 64,
                                        "messages": [{"role": "user", "content": "Reply with the single word OK."}]},
                             timeout=timeout)
    except requests.RequestException as exc:
        return None, time.time() - started, False, type(exc).__name__
    secs = time.time() - started
    note = ""
    ok = resp.status_code == 200
    if ok:
        try:
            ok = bool((resp.json()["choices"][0]["message"].get("content") or "").strip())
            note = "" if ok else "empty content"
        except Exception:  # noqa: BLE001
            ok, note = False, "unexpected body"
    return resp.status_code, secs, ok, note


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="")
    args = ap.parse_args()
    models = [m for m in args.models.split(",") if m] or list(config.llm_text_chain()) + [VL_MODEL]
    print(f"proxy: {config.LLM_PROXY_URL}")
    print(f"{'model':45} {'HTTP':>5} {'sec':>6}  result")
    for model in models:
        status, secs, ok, note = probe(model)
        print(f"{model:45} {status if status else '-':>5} {secs:6.1f}  {'OK' if ok else 'FAILED'} {note}".rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
