#!/usr/bin/env bash
# Manual backfill (read-only archive, resumes from its checkpoint). Example: tools/run_backfill.sh --max-pages 20
cd "$(dirname "$0")/.." && exec .venv/bin/python tools/run_backfill.py --start "$@"
