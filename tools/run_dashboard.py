"""Start the local dashboard (manual start). Binds 127.0.0.1 only, port DASHBOARD_PORT (default 8090), never 8080/8081.

usage: .venv/bin/python tools/run_dashboard.py [--db PATH] [--data-dir PATH] [--port N]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402
from dashboard import server  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db")
    ap.add_argument("--data-dir")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-migrate", action="store_true", help="do not migrate an older database at start (the dashboard then shows the migration page)")
    args = ap.parse_args(argv)
    path = args.db or str(db.DB_PATH)
    if not args.no_migrate:
        fixed = db.migrate_if_needed(path)
        if fixed:
            print(f"older database migrated ({len(fixed)} difference(s)); backup copy written in the backups folder next to it")
    try:
        httpd = server.build_server(path, args.data_dir, port=args.port)
    except server.BadBind as exc:
        print("REFUSED:", exc)
        return 2
    print(f"dashboard on http://127.0.0.1:{httpd.server_port}  (Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
