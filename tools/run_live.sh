#!/usr/bin/env bash
# Start the Live Monitor in this terminal (Ctrl-C stops it). Extra options are passed through, e.g. --background, --with-backfill.
cd "$(dirname "$0")/.." && exec .venv/bin/python tools/run_monitor.py --start "$@"
