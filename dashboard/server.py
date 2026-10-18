"""Start the dashboard: loopback only, port from the environment (DASHBOARD_PORT, default 8090), never 8080/8081."""
import os
import threading

from werkzeug.serving import make_server

from core import site_guard
from dashboard.app import create_app

FORBIDDEN_PORTS = (8080, 8081)  # the owner's proxies: never touched, never bound
DEFAULT_PORT = 8090


class BadBind(RuntimeError):
    pass


def resolve_port(port=None):
    port = int(port if port is not None else os.environ.get("DASHBOARD_PORT", DEFAULT_PORT))
    if port in FORBIDDEN_PORTS:
        raise BadBind(f"port {port} belongs to the proxies: refused")
    return port


def build_server(db_path=None, data_dir=None, host="127.0.0.1", port=None):
    """Create (not start) the HTTP server. Raises BadBind for a non-loopback host or a forbidden port."""
    if not site_guard.is_loopback_host(host):
        raise BadBind(f"host {host!r} is not loopback: the dashboard is local only (no remote access)")
    port = resolve_port(port)
    app = create_app(db_path, data_dir, port)
    server = make_server(host, port, app, threaded=True)
    app.config["EXPECTED_PORT"] = server.server_port  # L3-02: with port 0 the cross-origin port check must use the REAL bound port
    return server


class RunningDashboard:
    """The real server in a background thread (used by tests and the owner's manual check)."""

    def __init__(self, db_path=None, data_dir=None, port=None):
        self.server = build_server(db_path, data_dir, port=port)
        self.port = self.server.server_port
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"
