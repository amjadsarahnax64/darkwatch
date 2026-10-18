#!/usr/bin/env bash
# Dashboard on http://127.0.0.1:8090 (local only). Example: tools/run_dashboard.sh --db data/demo/demo.db
cd "$(dirname "$0")/.." && exec .venv/bin/python tools/run_dashboard.py "$@"
