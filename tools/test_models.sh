#!/usr/bin/env bash
# One minimal call per chain model through LLM_PROXY_URL; exits 0 even if the proxy is down.
cd "$(dirname "$0")/.." && .venv/bin/python tools/test_models.py "$@"
exit 0
