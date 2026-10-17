"""Local mock of the target forum (MyBB-like). Loopback only; never 8080/8081/8090.

Routes: login (cookie session), protected pages, paged thread list, thread pages and test-only
control endpoints. Modes simulate blocks: 403, 429, captcha, cloudflare, twofactor.
Selectors/paths are the defaults in config/darkforums_selectors.yaml.
"""
import secrets
import threading
from html import escape

from flask import Flask, jsonify, make_response, redirect, request
from werkzeug.serving import make_server

HOST, PORT = "127.0.0.1", 8765
THREADS_PER_PAGE = 20


def create_app(username="mockuser", credential="mock-credential-1"):
    app = Flask(__name__)
    state = {"mode": "normal", "total_pages": 3, "sessions": set(), "log": [], "login_posts": 0}
    app.config["MOCK_STATE"] = state

    def logged_in():
        return request.cookies.get("mock_sid") in state["sessions"]

    @app.before_request
    def modes():
        if request.path.startswith("/__mock"):
            return None
        state["log"].append((request.method, request.full_path.rstrip("?")))
        mode = state["mode"]
        if mode == "403":
            return make_response("<h1>Forbidden</h1>", 403)
        if mode == "429":
            return make_response("<h1>Slow down</h1>", 429)
        if mode == "cloudflare":
            return make_response("<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>", 503)
        return None

    def page(title, body):
        return f"<html><head><title>{escape(title)}</title></head><body>{body}</body></html>"

    @app.get("/member.php")
    def login_form():
        if request.args.get("action") == "logout":
            state["sessions"].discard(request.cookies.get("mock_sid"))
            return redirect("/member.php?action=login")
        extra = "<script src='https://www.google.com/recaptcha/api.js'></script><div class='g-recaptcha'></div>" \
            if state["mode"] == "captcha" else ""
        return page("Login", "<form method='post' action='/member.php'><input type='hidden' name='action' value='do_login'><input type='hidden' name='my_post_key' value='tok-abc123'>"
                    "<input name='username'><input type='password' name='password'>"
                    f"<input type='checkbox' name='remember' value='yes'><button>Login</button></form>{extra}")

    @app.post("/member.php")
    def login_post():
        state["login_posts"] += 1
        if state["mode"] == "captcha":
            return page("Login", "<script src='https://www.google.com/recaptcha/api.js'></script>")
        ok = request.form.get("username") == username and request.form.get("password") == credential
        if not ok:
            return page("Login", "<div class='error'>Invalid username or password.</div>")
        if state["mode"] == "twofactor":
            return page("Verification", "<p>Enter your two-factor authentication code</p>")
        sid = secrets.token_hex(16)
        state["sessions"].add(sid)
        resp = redirect("/index.php")
        resp.set_cookie("mock_sid", sid, httponly=True, max_age=30 * 24 * 3600)
        return resp

    def protected(body_fn):
        def view(*args, **kwargs):
            if not logged_in():
                return redirect("/member.php?action=login")
            return body_fn(*args, **kwargs)
        view.__name__ = body_fn.__name__
        return view

    @app.get("/index.php")
    @protected
    def index():
        return page("Home", "<a href='/member.php?action=logout'>Logout</a><a href='/forumdisplay.php?fid=1'>Databases</a>")

    @app.get("/usercp.php")
    @protected
    def usercp():
        return page("User CP", "<a href='/member.php?action=logout'>Logout</a><p>Welcome back</p>")

    @app.get("/forumdisplay.php")
    @protected
    def forum():
        n = int(request.args.get("page", 1))
        rows = "".join(f"<li class='thread'><a href='/showthread.php?tid={(n - 1) * THREADS_PER_PAGE + i}'>Thread {(n - 1) * THREADS_PER_PAGE + i}</a></li>"
                       for i in range(1, THREADS_PER_PAGE + 1))
        return page(f"Databases - page {n}", f"<a href='/member.php?action=logout'>Logout</a><div class='pages'>{state['total_pages']}</div><ul>{rows}</ul>")

    @app.get("/showthread.php")
    @protected
    def thread():
        tid = request.args.get("tid", "0")
        return page(f"Thread {tid}", f"<div class='post'>Synthetic post body {tid}</div><img src='/leak_{tid}.png'>"
                    "<img src='http://example.invalid/tracker.png'>")

    @app.get("/redir")
    def redir():
        return redirect(request.args["to"])

    @app.post("/redir")
    def redir_post():
        return redirect(request.args["to"], code=307)

    @app.get("/leak_<name>.png")
    def image(name):
        return make_response(b"\x89PNG", 200, {"Content-Type": "image/png"})

    # ---- test-only control -------------------------------------------------------------------
    @app.post("/__mock/control")
    def control():
        data = request.get_json(force=True)
        for key in ("mode", "total_pages"):
            if key in data:
                state[key] = data[key]
        if data.get("expire_sessions"):
            state["sessions"].clear()
        if data.get("reset_log"):
            state["log"].clear()
            state["login_posts"] = 0
        return jsonify(ok=True)

    @app.get("/__mock/state")
    def get_state():
        return jsonify(mode=state["mode"], log=state["log"], login_posts=state["login_posts"])

    return app


class MockServer:
    def __init__(self, username="mockuser", credential="mock-credential-1", port=PORT):
        self.app = create_app(username, credential)
        self.state = self.app.config["MOCK_STATE"]
        self._server = make_server(HOST, port, self.app, threaded=True)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self.base_url = f"http://{HOST}:{port}"

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._server.shutdown()

    def reset(self):
        self.state.update(mode="normal", total_pages=3, login_posts=0)
        self.state["sessions"].clear()
        self.state["log"].clear()
