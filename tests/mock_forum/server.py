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


# ---- pages that follow the REAL structure captured from the site (placeholders only, no real text) --------
def render_list(page, total_pages, per_page=THREADS_PER_PAGE, offset=0):
    rows = []
    for i in range(1, (per_page if page <= total_pages else 0) + 1):  # pages beyond the last one are empty
        tid = (page - 1) * per_page + i + offset  # offset > 0 simulates NEW threads arriving on top
        prefix = "<span class='rf_tprefix' style='background-color: #7a77a7;'>DATABASE</span> " if i % 2 else ""
        started = "<span title='05-07-24, 02:34 PM'>Today</span>, 10:04 AM" if i % 3 else "05-07-24, 02:34 PM"
        rows.append(
            "<tr class='inline_row'>"
            "<td class='trow1 forumdisplay_regular' width='2%'><span class='thread_status newfolder'></span></td>"
            "<td class='trow1 forumdisplay_regular' colspan='3'><div><span>"
            f"{prefix}<span class='subject_new' id='tid_{tid}'><a href='Thread-Synthetic-{tid}'>Synthetic thread {tid}</a></span>"
            f"</span><div><span class='author smalltext'><a href='User-synth-{tid}'><span class='memrpc'>synth{tid}</span></a></span>"
            f"<span class='forum-display__thread-date'><i class='far fa-clock'></i> {started}</span></div></div></td>"
            f"<td class='trow1 forumdisplay_regular'><a href='misc.php?action=whoposted&tid={tid}'>{tid % 7}</a></td>"
            f"<td class='trow1 forumdisplay_regular'>{1000 + tid}</td>"
            "<td class='trow1 forumdisplay_regular'><span class='lastpost smalltext'>3 minutes ago</span></td></tr>")
    nav = [f"<span class='pagination_current'>{page}</span>" if n == page else
           f"<a class='pagination_page' href='Forum-Databases?page={n}'>{n}</a>" for n in range(1, min(total_pages, 5) + 1)]
    return ("<html><head><title>Databases</title></head><body><div class='pagination'>"
            f"<span class='pages'>Pages ({total_pages}):</span>{''.join(nav)}"
            f"<a class='pagination_last' href='Forum-Databases?page={total_pages}'>{total_pages}</a>"
            f"<a class='pagination_next' href='Forum-Databases?page={page + 1}'>Next »</a></div>"
            f"<table>{''.join(rows)}</table></body></html>")


# Content variants (opt-in with /__mock/control {"variants": true}): 8 SYNTHETIC posts, Arabic / English / mixed, Palestinian and not. Each has an image with matching text and links.
VARIANTS = [
    ("Ramallah telecom customers", "Leak of subscribers of a Ramallah telecom company. Fields: name, phone, e-mail, city.", ["Layla Haddad | 0599555101 | Ramallah", "Omar Nassar | 0568555202 | Ramallah"],
     ["https://docs.example-host.invalid/guide.html", "https://bit.ly/3Ram001"]),
    ("قاعدة بيانات عملاء بنك في نابلس", "تسريب بيانات عملاء بنك في نابلس: الاسم، الهاتف، الايبان.", ["IBAN PS92PALS000000000400123456780 | 0569876543 | نابلس"],
     ["http://abcdefghijklmnopqrstuvwxyz234567abcdefghijklmnopqrstuvwx.onion/dump", "https://files.example-host.invalid/bank.zip"]),
    ("Texas online shop dump", "Fresh dump of an online shop in Austin Texas: 80k rows, emails, hashed passwords.", ["John Doe | john@example-mail.test | Austin Texas", "order 4821 | card 4000 0012 3456 7899"],
     ["https://shop.example-host.invalid/p?id=7&utm_source=x"]),
    ("Employees list - قائمة موظفين", "Employees with salaries - قائمة الموظفين. Phones 052-1234567 and 054-7654321, Tel Aviv.", ["Dana Levi | 052-1234567 | Tel Aviv", "Moti Cohen | 054-7654321 | Haifa"],
     ["http://192.168.1.10/router", "https://example-host.invalid/redirect?url=http://evil.example-host.invalid/"]),
    ("بيانات فندق في الرياض", "سجلات حجوزات فندق في الرياض: جوازات، ايميلات، مبالغ.", ["محمد العتيبي | 0501234567 | الرياض"], ["https://hotel.example-host.invalid/records"]),
    ("جامعة بيرزيت - بيانات طلاب / students", "بيانات طلاب جامعة بيرزيت: الاسم، البريد student1@birzeit.edu.ps، الكلية.", ["Rana Odeh | student1@birzeit.edu.ps | Birzeit"],
     ["https://mirror.example-host.invalid/students.csv", "http://xn--pple-43d.example-host.invalid/login"]),
    ("Gaza clinic patients", "Patient records of a clinic in Gaza with ID numbers and phones 0599123456.", ["Sami Qasem | 0599123456 | Gaza", "Hala Taha | 0568001122 | Rafah"], ["https://paste.example-host.invalid/abc"]),
    ("Dubai hotel group", "Booking records from a hotel group in Dubai: passports, e-mails, nights.", ["Karim Odeh | karim@example-mail.test | Dubai"], ["https://hotel2.example-host.invalid/b"]),
]


def variant_png(tid):
    import io
    from PIL import Image, ImageDraw, ImageFont
    title, _body, lines, _links = VARIANTS[int(tid) % len(VARIANTS)]
    arabic = any("\u0600" <= ch <= "\u06ff" for ch in "".join(lines))
    font = ImageFont.truetype("/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf" if arabic else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 30)
    img = Image.new("RGB", (1000, 60 + 55 * len(lines)), "white")
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((30, 30 + i * 55), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render_thread(tid, locked=False, revealed=False, variants=False):
    extra = ""
    if locked and not revealed:
        extra = "<div class='hidden-lock'>Reply to this thread to see the hidden content.</div>"
    elif revealed:
        extra = (f"<div class='hidden-content'><span>Hidden part: credentials sample</span> <a href='http://example.invalid/hidden/{tid}.zip'>mirror</a> "
                 f"<img class='mycode_img' src='/hidden_{tid}.png'> see http://example.invalid/hidden-more</div>")
    v_title, v_body, v_links = (None, None, None)
    if variants and str(tid).isdigit():
        v_title, v_body, _lines, v_links = VARIANTS[int(tid) % len(VARIANTS)]
    return (
        "<html><head><title>Synthetic thread</title></head><body>"
        "<div class='thread-info__thread'><span class='thread-info__name rounded'><strong>"
        f"<span class='rf_tprefix'>DATABASE</span>{v_title or 'Synthetic thread ' + str(tid)}</strong></span></div>"
        f"<div class='post classic' id='post_{tid}1'><div class='post_author'><div class='post_user-profile'>"
        f"<a href='User-synth-{tid}'><span class='memrpc'>synth{tid}</span></a></div></div>"
        "<div class='post_content'><div class='post_head'><span class='post_date'>"
        "<span title='14-10-26, 02:12 AM'>8 minutes ago</span></span></div>"
        f"<div class='post_body scaleimages' id='pid_{tid}1'><img class='mycode_img' src='/leak_{tid}.png' width='500'>"
        f"<br><span class='mycode_b'>Records: 1200</span><br>" + (f"<div>{escape(v_body)}</div>" + "".join(f"<a href='{escape(u)}'>link</a> " for u in v_links) if v_body else "") +
        "<div class='codeblock'><div class='title'>Sample</div><div class='body'><code>id,name,phone\n1,alice,0599000000</code></div></div>"
        + ("<a href='http://example.invalid/dl/file.zip'>download</a> see http://example.invalid/more" if not v_body else "") + "</div>" + extra + "</div></div>"
        f"<form action='newreply.php?tid={tid}&processed=1' method='post'><input type='hidden' name='my_post_key' value='tok-abc123'>"
        f"<input type='hidden' name='tid' value='{tid}'><textarea name='message'></textarea><input type='submit'></form>"
        "</body></html>")


def create_app(username="mockuser", credential="mock-credential-1"):
    app = Flask(__name__)
    state = {"mode": "normal", "total_pages": 3, "sessions": set(), "log": [], "login_posts": 0, "replies": [], "replied": set(), "offset": 0}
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
        if mode == "503_cf_after_redirect" and request.path.startswith("/Forum-Databases"):      # D-112: only the TARGET of a redirect answers 503 + cf-mitigated (the real session pattern: 3xx then 5xx)
            return make_response("<html><head><title>Unavailable</title></head><body>down</body></html>", 503, {"Server": "mock-edge", "cf-mitigated": "challenge"})
        if mode in ("maintenance_503", "maintenance_200", "maintenance_challenge"):      # D-113
            from tests.mock_forum.page_types import closed_board
            extra = "<p>Checking your browser before accessing</p>" if mode == "maintenance_challenge" else ""
            return make_response(closed_board(extra), 200 if mode == "maintenance_200" else 503, {"Server": "mock-edge"})
        if mode in ("503_plain", "503_cfmitigated", "503_challenge_body", "429_retry_after"):      # D-111: error answers with headers (incl. a cookie that must never reach the evidence)
            from tests.mock_forum.page_types import themed
            headers = {"Server": "mock-edge", "Retry-After": "120", "CF-Ray": "abc123-FRA", "Set-Cookie": "secretcookie=SECRETVALUE; Path=/", "Location-Hint": "x"}
            if mode == "503_cfmitigated":
                headers["cf-mitigated"] = "challenge"
            if mode == "503_challenge_body":
                return make_response("<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing</body></html>", 503, headers)
            if mode == "429_retry_after":
                return make_response(themed("Slow down", "Please slow down."), 429, headers)
            return make_response(themed("Unavailable", "The service is temporarily unavailable. Contact victim@example.com"), 503, headers)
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
                    "<input name='username'><input type='password' name='password'><input type='hidden' name='url' value=''>"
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
        if state.get("single_session"):            # a new login invalidates every older session (some forums do)
            state["sessions"].clear()
        if not state.get("break_new_sessions"):    # option: the login "works" but the session it hands out is not valid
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


    @app.get("/Forum-Databases")
    def real_list():
        return render_list(int(request.args.get("page", 1)), state["total_pages"], offset=state["offset"])

    @app.get("/Thread-Synthetic-<tid>")
    @protected
    def real_thread(tid):
        if state.get("thread_page_type"):          # D-107: answer with one of the page types of tests/mock_forum/page_types.py instead of a thread
            from tests.mock_forum.page_types import PAGES
            html, status = PAGES[state["thread_page_type"]]
            return make_response(html, status)
        locked = tid.isdigit() and int(tid) % 5 == 0  # every 5th thread hides content until the visitor replies
        return render_thread(tid, locked=locked, revealed=locked and (request.cookies.get("mock_sid"), tid) in state["replied"], variants=state.get("variants", False))

    @app.post("/newreply.php")
    @protected
    def newreply():
        tid = request.args.get("tid", "")
        if request.form.get("my_post_key") != "tok-abc123" or not request.form.get("message", "").strip():
            return make_response("<h1>Invalid reply</h1>", 400)
        state["replies"].append((tid, request.form["message"], request.cookies.get("mock_sid")))
        state["replied"].add((request.cookies.get("mock_sid"), tid))
        return redirect(f"/Thread-Synthetic-{tid}")

    @app.get("/hidden_<name>.png")
    def hidden_image(name):
        return make_response(b"\x89PNG", 200, {"Content-Type": "image/png"})

    @app.get("/redir")
    def redir():
        return redirect(request.args["to"])

    @app.post("/redir")
    def redir_post():
        return redirect(request.args["to"], code=307)

    @app.get("/leak_<name>.png")
    def image(name):
        if state.get("variants") and name.isdigit():
            return make_response(variant_png(name), 200, {"Content-Type": "image/png"})
        return make_response(b"\x89PNG", 200, {"Content-Type": "image/png"})

    # ---- heavy pages for the real-Chromium route-guard test (D-089): sub-resources of every type, and redirect chains. Paths are NOT under /__mock so the request log sees them.
    @app.get("/heavy")
    def heavy_page():
        n = int(request.args.get("scripts", 5))
        scripts = "".join(f"<script src='/static/s{i}.js'></script>" for i in range(n))
        imgs = "".join(f"<img src='/static/img{i}.png' width='1' height='1'>" for i in range(3))
        body = ("<link rel='stylesheet' href='/static/a.css'>" + imgs + "<video src='/static/v.mp4' preload='auto' width='10' height='10'></video>"
                + scripts + "<script>fetch('/static/x.json').catch(function(){});</script><p class='f'>Heavy synthetic page</p>")
        return page("Heavy", body)

    @app.get("/static/<name>")
    def static_file(name):
        if name == "a.css":
            return make_response("@font-face{font-family:F;src:url(/static/f.woff2)} .f{font-family:F}", 200, {"Content-Type": "text/css"})
        if name.endswith(".js"):
            return make_response("window.__n=(window.__n||0)+1;", 200, {"Content-Type": "application/javascript"})
        if name.endswith(".png"):
            return make_response(b"\x89PNG\r\n\x1a\n", 200, {"Content-Type": "image/png"})
        if name.endswith(".json"):
            return make_response("{}", 200, {"Content-Type": "application/json"})
        return make_response(b"x", 200, {"Content-Type": "application/octet-stream"})

    @app.get("/redir/<int:n>")
    def redirect_chain(n):
        return redirect(f"/redir/{n - 1}") if n > 0 else page("Landing", "<p>Landing page</p>")

    @app.get("/out1")
    def out_first():                      # an open-redirect style chain: forum -> forum -> ANOTHER host
        return redirect("/out2")

    @app.get("/out2")
    def out_second():
        return redirect(request.args.get("to", "http://localhost:8765/heavy?scripts=1"))

    @app.get("/listredir")
    def list_redirect():                  # the list page behind a redirect hop (like a canonical-URL redirect)
        return redirect(f"/Forum-Databases?page={request.args.get('page', 1)}")

    @app.get("/rel/start")
    def rel_start():                      # a RELATIVE Location (no leading slash)
        return make_response("", 302, {"Location": "next"})

    @app.get("/rel/next")
    def rel_next():
        return page("Relative landing", "<p>Relative landing</p>")

    @app.get("/proto")
    def proto():                          # a PROTOCOL-RELATIVE Location to another host name
        return make_response("", 302, {"Location": "//localhost:8765/heavy?scripts=1"})

    @app.get("/heavyredir")
    def heavy_redirect():                 # N scripts, each behind a 2-hop redirect chain
        n = int(request.args.get("n", 30))
        return page("HeavyRedirect", "".join(f"<script src='/static/r{i}.js'></script>" for i in range(n)))

    @app.get("/static/r<int:i>.js")
    def script_hop_one(i):
        return redirect(f"/static/q{i}.js")

    @app.get("/static/q<int:i>.js")
    def script_hop_two(i):
        return redirect("/static/final.js")

    @app.get("/postform")
    def postform():
        return page("Form", f"<form method='post' action='/post{request.args.get('code', '302')}'><input name='a' value='b'><button>go</button></form>")

    @app.route("/post<int:code>", methods=["POST"])
    def post_redirect(code):
        return make_response("", code, {"Location": "/after"})

    @app.route("/after", methods=["GET", "POST"])
    def after():
        state.setdefault("after_seen", []).append((request.method, len(request.get_data())))
        return page("After", "<p>After the POST</p>")

    # ---- test-only control -------------------------------------------------------------------
    @app.post("/__mock/control")
    def control():
        data = request.get_json(force=True)
        for key in ("mode", "total_pages", "offset", "variants", "single_session", "break_new_sessions", "thread_page_type"):
            if key in data:
                state[key] = data[key]
        if data.get("expire_sessions"):
            state["sessions"].clear()
        if data.get("reset_log"):
            state["log"].clear()
            state["login_posts"] = 0
            state["replies"].clear()
            state["replied"].clear()
        return jsonify(ok=True)

    @app.get("/__mock/state")
    def get_state():
        return jsonify(mode=state["mode"], log=state["log"], login_posts=state["login_posts"], replies=state["replies"], offset=state["offset"])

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
        self.state.update(mode="normal", total_pages=3, login_posts=0, offset=0, single_session=False, break_new_sessions=False)
        self.state["sessions"].clear()
        self.state["replies"].clear()
        self.state["replied"].clear()
        self.state["log"].clear()
