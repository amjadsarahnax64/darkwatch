"""Start the local dashboard (manual start). Binds 127.0.0.1 only, port DASHBOARD_PORT (default 8090), never 8080/8081.

usage: .venv/bin/python tools/run_dashboard.py [--db PATH] [--data-dir PATH] [--port N]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dashboard import server  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db")
    ap.add_argument("--data-dir")
    ap.add_argument("--port", type=int)
    args = ap.parse_args(argv)
    try:
        httpd = server.build_server(args.db, args.data_dir, port=args.port)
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
