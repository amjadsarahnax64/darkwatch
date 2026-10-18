"""Start the local dashboard (manual start). Binds 127.0.0.1 only, port DASHBOARD_PORT (default 8090), never 8080/8081.

usage: .venv/bin/python tools/run_dashboard.py [--db FILE.db | --db FOLDER] [--data-dir PATH] [--port N]
  --db      the database FILE (e.g. data/demo/demo.db); a folder is accepted if it contains exactly one .db file
  --data-dir where BLOCKED.flag / kill flags live (default: the folder of the database)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402
from dashboard import server  # noqa: E402


def resolve_db(arg):
    """--db may be a .db file or a folder holding exactly one .db file; anything else is refused with the choices listed."""
    path = Path(arg) if arg else db.DB_PATH
    if path.is_dir():
        found = sorted(path.glob("*.db"))
        if len(found) != 1:
            raise SystemExit(f"{path} is a folder with {len(found)} .db files; pass the file itself" + (": " + ", ".join(f.name for f in found) if found else ""))
        return found[0]
    return path


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", help="database FILE (e.g. data/demo/demo.db) or a folder with exactly one .db file; default data/darkwatch.db")
    ap.add_argument("--data-dir")
    ap.add_argument("--port", type=int)
    ap.add_argument("--no-migrate", action="store_true", help="do not migrate an older database at start (the dashboard then shows the migration page)")
    args = ap.parse_args(argv)
    path = str(resolve_db(args.db))
    data_dir = args.data_dir or (str(Path(path).parent) if args.db else None)
    if not args.no_migrate:
        fixed = db.migrate_if_needed(path)
        if fixed:
            print(f"older database migrated ({len(fixed)} difference(s)); backup copy written in the backups folder next to it")
    try:
        httpd = server.build_server(path, data_dir, port=args.port)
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
