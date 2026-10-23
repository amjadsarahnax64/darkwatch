"""Create data/real_site_requests.jsonl and backfill the 6 HISTORICAL contacts with the real forum (phase 6, 2026-10-17), once. Idempotent: refuses to add them twice.

Facts used (all from files in this repo, nothing from memory): data/capture_request_count.txt = 6; DECISIONS_LOCAL.md D-023 (4 real pages + 1 login POST, 5 requests, owner GO D-022) and
D-024 (ONE more regular leak thread = request 6 of 6); PROGRESS.md entry of 2026-10-17 19:38 (local time, UTC+03:00) for the first five, and the mtime of capture_request_count.txt (19:45:17 local) for the sixth. The order of the first five and the exact seconds are NOT recorded
anywhere, so the rows carry `ts_approx: true`; the host is the one named by the owner for the target (darkforums.as); no URL, body or text.
  .venv/bin/python tools/backfill_real_site_ledger.py [--data-dir DIR]"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, site_guard  # noqa: E402

HOST = "darkforums.as"
# (utc approx, purpose, method)
HISTORICAL = [
    ("2026-10-17T16:38:00Z", "phase6 sample capture: login page", "GET"),
    ("2026-10-17T16:38:00Z", "phase6 sample capture: list page (anonymous)", "GET"),
    ("2026-10-17T16:38:00Z", "phase6 sample capture: login POST", "POST"),
    ("2026-10-17T16:38:00Z", "phase6 sample capture: list page (logged in)", "GET"),
    ("2026-10-17T16:38:00Z", "phase6 sample capture: leak thread before reply", "GET"),
    ("2026-10-17T16:45:17Z", "phase6 extra thread capture (request 6 of 6)", "GET"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir")
    a = ap.parse_args(argv)
    d = Path(a.data_dir) if a.data_dir else config.DATA_DIR
    count_file = d / "capture_request_count.txt"
    declared = int(count_file.read_text().strip()) if count_file.is_file() else None
    if declared is not None and declared != len(HISTORICAL):
        print(f"REFUSED: capture_request_count.txt says {declared}, this tool backfills {len(HISTORICAL)}: check by hand")
        return 2
    try:
        have = [r for r in site_guard.ledger_read(d) if r.get("historical")]
    except site_guard.LedgerError:
        have = []
    if have:
        print(f"nothing to do: {len(have)} historical rows already in {site_guard.ledger_path(d)}")
        return 0
    for i, (ts, purpose, method) in enumerate(HISTORICAL, 1):
        site_guard.ledger_append(d, {"event": "request", "id": f"hist-{i}", "ts": ts, "phase": "phase6-2026-10-17", "purpose": purpose, "method": method, "host": HOST, "historical": True, "ts_approx": True,
                                     "source": "capture_request_count.txt + D-023/D-024 + PROGRESS.md"})
    print("ledger:", site_guard.ledger_path(d), "total", site_guard.ledger_total(d))
    return 0


if __name__ == "__main__":
    sys.exit(main())
