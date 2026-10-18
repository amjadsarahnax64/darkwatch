#!/usr/bin/env bash
# One command to try the Live Monitor on the mock forum + synthetic demo DB. See tools/demo_monitor.py for the steps.
cd "$(dirname "$0")/.." && exec .venv/bin/python tools/demo_monitor.py "$@"
