"""DarkWatch dashboard: a READ-ONLY viewer over the main database.

* reads through a read-only SQLite connection (mode=ro + query_only); the single write it can trigger (an alert's review
  state) is delegated to core.alert_states, so no write SQL lives in this package;
* binds to loopback only (see dashboard/server.py), never 8080/8081, no external scripts, fonts or images (offline);
* every text that can come from a leak (titles, authors, alert messages, quotes, hidden content, links, file names...)
  is rendered through Jinja autoescape; links found in leaks are shown as plain text, NEVER as clickable <a href>;
* israel_only leaks have their own section with no banner/alert styling (decision 6); the ambiguous list is a plain list.
"""
import hashlib
import hmac
from contextlib import contextmanager
import json
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, redirect, render_template, request, url_for

from core import pii_mask, urltext, model_ledger, alert_states, backfill_eta, block_detector, checkpoints, config, db, hidden_placeholder, request_budget, reply_variants, scheduler, site_guard
from adapters.darkforums import reply, selectors

PAGE_SIZE = 50
PALESTINE_RELEVANCE_TIP = "How relevant this leak is to Palestine: palestine / israel_only / ambiguous / not_applicable. It is NOT the country of the victim - see the 'Victim country' column."


def countries_text(value):
    """The analysis `countries` field (a JSON list text, or already a list) as 'Peru, Argentina'; '-' when empty or unreadable. Plain text only (the template escapes it)."""
    if value in (None, ""):
        return "-"
    items = value
    if isinstance(value, str):
        try:
            items = json.loads(value)
        except ValueError:
            items = [value]
    if not isinstance(items, (list, tuple)):
        items = [items]
    names = [" ".join(str(i).split())[:60] for i in items if isinstance(i, (str, int)) and str(i).strip()]
    return ", ".join(names[:6]) or "-"


LIST_SIZE = 200  # rows per page of the review lists (alerts, urgent, attention, geo-review, replies); L5-04: never truncate silently
MAX_PAGE = 100000
ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def _like(text):
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def create_app(db_path=None, data_dir=None, port=None):
    app = Flask(__name__)
    app.config["DB_PATH"] = str(db_path or db.DB_PATH)
    app.config["DATA_DIR"] = Path(data_dir) if data_dir else config.DATA_DIR
    app.config["CSRF_SECRET"] = secrets.token_bytes(32)
    app.config["EXPECTED_PORT"] = port
    app.jinja_env.autoescape = True
    app.jinja_env.globals["pii"] = lambda text: pii_mask.mask(text) if pii_mask.enabled(request.args.get("raw") == "1") else text      # D-094: real personal data is masked on screen by default (?raw=1 shows it)
    app.jinja_env.globals["pii_on"] = lambda: pii_mask.enabled(request.args.get("raw") == "1")
    app.jinja_env.globals["url_clean"] = urltext.clean_for_display
    app.jinja_env.globals["countries_text"] = countries_text      # D-110: the victim COUNTRY (analysis `countries`), a column of its own
    app.jinja_env.globals["PALESTINE_RELEVANCE_TIP"] = PALESTINE_RELEVANCE_TIP
    app.jinja_env.globals["is_partial_summary"] = hidden_placeholder.is_partial_summary
    app.jinja_env.globals["hidden_ph"] = lambda text, status: status != "revealed" and hidden_placeholder.detect(text)    # D-077: the site's placeholder is still the only text
    app.jinja_env.finalize = lambda value: value.replace("\x00", "") if isinstance(value, str) else value  # no raw NUL bytes in the HTML

    @contextmanager
    def read():
        conn = sqlite3.connect(f"file:{app.config['DB_PATH']}?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        try:
            yield conn
        finally:
            conn.close()

    def csrf_token():
        return hmac.new(app.config["CSRF_SECRET"], b"alert-state", hashlib.sha256).hexdigest()

    @app.before_request
    def only_loopback_host():
        host = (request.host or "").rsplit(":", 1)[0]
        if host not in ALLOWED_HOSTS:  # DNS-rebinding protection: only the loopback names are served
            abort(400)

    @app.before_request
    def schema_must_be_current():
        # an older database (e.g. without the alert-state columns) gets a clear page, never a 500
        if request.path == "/healthz" or request.path.startswith("/static/") or app.config.get("SCHEMA_OK"):
            return None
        gaps = db.schema_gaps(app.config["DB_PATH"])
        if gaps:
            return render_template("migrate.html", gaps=gaps[:30], total=len(gaps), db_path=app.config["DB_PATH"]), 503
        app.config["SCHEMA_OK"] = True
        return None

    @app.after_request
    def headers(resp):
        resp.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
                                                   "base-uri 'none'; frame-ancestors 'none'")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def common():
        blocked = block_detector.is_blocked(app.config["DATA_DIR"])
        return {"blocked": blocked, "csrf": csrf_token(),
                "blocked_info": (block_detector.flag_path(app.config["DATA_DIR"]).read_text(errors="replace")[:300] if blocked else "")}

    def page_args():
        try:
            page = min(max(1, int(request.args.get("page", 1))), MAX_PAGE)
        except (ValueError, OverflowError):
            page = 1
        return page, (page - 1) * PAGE_SIZE

    def list_page():
        page, _ = page_args()
        return page, (page - 1) * LIST_SIZE

    def pager(total, page):
        return {"total": total, "page": page, "pages": max(1, -(-total // LIST_SIZE)), "size": LIST_SIZE,
                "first": min(total, (page - 1) * LIST_SIZE + 1) if total else 0, "last": min(total, page * LIST_SIZE)}

    # ------------------------------------------------------------------ overview
    @app.get("/")
    def overview():
        with read() as c:
            one = lambda q, *a: c.execute(q, a).fetchone()[0]  # noqa: E731
            counts = {
                "leaks": one("SELECT COUNT(*) FROM leaks"), "backfill": one("SELECT COUNT(*) FROM leaks WHERE origin = 'backfill'"),
                "analysed": one("SELECT COUNT(DISTINCT leak_id) FROM leak_analysis"),
                "queued": one("SELECT COUNT(*) FROM leaks WHERE hidden_content_status = 'queued'"),
                "revealed": one("SELECT COUNT(*) FROM leaks WHERE hidden_content_status = 'revealed'"),
                "urgent_palestine": one("SELECT COUNT(*) FROM urgent_leaks WHERE geo_classification = 'palestine'"),
                "urgent_israel": one("SELECT COUNT(*) FROM urgent_leaks WHERE geo_classification = 'israel_only'"),
                "attention": one("SELECT COUNT(*) FROM leaks WHERE needs_manual_attention = 1"),
                "ambiguous": one("SELECT COUNT(*) FROM geo_ambiguous_log"),
                "awaiting_analysis": one("SELECT COUNT(*) FROM leaks l WHERE NOT EXISTS (SELECT 1 FROM leak_analysis a WHERE a.leak_id = l.id)"),
                "degraded_labels": one("SELECT COUNT(*) FROM leak_analysis a WHERE a.needs_reanalysis >= 1 AND a.id = (SELECT MAX(b.id) FROM leak_analysis b WHERE b.leak_id = a.leak_id AND b.pass_type = a.pass_type)"),
            }
            alert_counts = {r["state"]: r["n"] for r in c.execute("SELECT state, COUNT(*) AS n FROM alerts WHERE alert_type = 'palestine_leak' GROUP BY state")}
            system_open = one("SELECT COUNT(*) FROM alerts WHERE alert_type != 'palestine_leak' AND state = 'new'")
            backfill = {"last_page": checkpoints.get(c, "backfill_list_last_page", "-")}
            health = [dict(r) for r in c.execute("SELECT model, status, consecutive_failures, last_error FROM model_health ORDER BY model")]
        try:                       # D-094 (D): the ledger's LAST real call of every model next to the health table, and the chain models that have no health row yet
            ledger_last = model_ledger.last_outcomes(app.config["DATA_DIR"])
        except Exception:  # noqa: BLE001 - a missing / unreadable ledger never breaks the page
            ledger_last = {}
        by_model = {h["model"]: h for h in health}
        for name in [*config.llm_text_chain(), *ledger_last]:
            by_model.setdefault(name, {"model": name, "status": "no health record", "consecutive_failures": 0, "last_error": None})
        for name, h in by_model.items():
            h["ledger"] = ledger_last.get(name)
        health = sorted(by_model.values(), key=lambda h: h["model"])
        return render_template("overview.html", counts=counts, alert_counts=alert_counts, system_open=system_open, backfill=backfill,
                               health=health, status=_system_status(app, read))

    # ------------------------------------------------------------------ alerts
    @app.get("/alerts")
    def alerts():
        state = request.args.get("state", "")
        page, offset = list_page()
        with read() as c:
            where, args = ("AND a.state = ?", [state]) if state in alert_states.STATES else ("", [])
            palestine = c.execute(f"SELECT a.*, l.title AS leak_title, l.description AS leak_description, l.hidden_content_status AS leak_status, "
                                  "(SELECT geo_classification FROM leak_analysis x WHERE x.leak_id = a.leak_id ORDER BY x.analyzed_at DESC, x.id DESC LIMIT 1) AS leak_geo, "
                                  "(SELECT countries FROM leak_analysis x WHERE x.leak_id = a.leak_id ORDER BY x.analyzed_at DESC, x.id DESC LIMIT 1) AS victim_countries "
                                  f"FROM alerts a LEFT JOIN leaks l ON l.id = a.leak_id "
                                  f"WHERE a.alert_type = 'palestine_leak' {where} ORDER BY a.id DESC LIMIT {LIST_SIZE} OFFSET ?", [*args, offset]).fetchall()
            system = c.execute(f"SELECT a.* FROM alerts a WHERE a.alert_type != 'palestine_leak' {where} ORDER BY a.id DESC LIMIT {LIST_SIZE} OFFSET ?",
                               [*args, offset]).fetchall()
            n_pal = c.execute(f"SELECT COUNT(*) FROM alerts a WHERE a.alert_type = 'palestine_leak' {where}", args).fetchone()[0]
            n_sys = c.execute(f"SELECT COUNT(*) FROM alerts a WHERE a.alert_type != 'palestine_leak' {where}", args).fetchone()[0]
        return render_template("alerts.html", palestine=palestine, system=system, states=alert_states.STATES, selected=state,
                               pg_pal=pager(n_pal, page), pg_sys=pager(n_sys, page))

    @app.post("/alerts/<int:alert_id>/state")
    def alert_state(alert_id):
        origin = request.headers.get("Origin")
        if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            abort(403)  # a cross-site browser request
        if origin and origin != "null" and (urlparse(origin).hostname not in ("127.0.0.1", "localhost", "::1")
                                            or (app.config["EXPECTED_PORT"] and urlparse(origin).port not in (None, app.config["EXPECTED_PORT"]))):
            abort(403)
        if not hmac.compare_digest(request.form.get("csrf", "").encode("utf-8", "replace"), csrf_token().encode()):
            abort(403)
        new_state = request.form.get("state", "")
        if new_state not in alert_states.STATES:
            abort(400)
        if not alert_states.set_state(app.config["DB_PATH"], alert_id, new_state, request.form.get("note", "")):
            abort(404)
        return redirect(url_for("alerts"), code=303)

    # ------------------------------------------------------------------ urgent view (+ israel_only section)
    @app.get("/urgent")
    def urgent():
        page, offset = list_page()
        with read() as c:
            palestine = c.execute("SELECT id, title, actor, published_at, origin, hidden_content_status, description, geo_classification AS geo, "
                                  "(SELECT countries FROM leak_analysis x WHERE x.leak_id = urgent_leaks.id ORDER BY x.analyzed_at DESC, x.id DESC LIMIT 1) AS victim_countries FROM urgent_leaks "
                                  f"WHERE geo_classification = 'palestine' ORDER BY id DESC LIMIT {LIST_SIZE} OFFSET ?", (offset,)).fetchall()
            israel = c.execute("SELECT id, title, actor, published_at, origin, hidden_content_status, description, geo_classification AS geo, "
                               "(SELECT countries FROM leak_analysis x WHERE x.leak_id = urgent_leaks.id ORDER BY x.analyzed_at DESC, x.id DESC LIMIT 1) AS victim_countries FROM urgent_leaks "
                               f"WHERE geo_classification = 'israel_only' ORDER BY id DESC LIMIT {LIST_SIZE} OFFSET ?", (offset,)).fetchall()
            n_pal = c.execute("SELECT COUNT(*) FROM urgent_leaks WHERE geo_classification = 'palestine'").fetchone()[0]
            n_isr = c.execute("SELECT COUNT(*) FROM urgent_leaks WHERE geo_classification = 'israel_only'").fetchone()[0]
        return render_template("urgent.html", palestine=palestine, israel=israel, pg_pal=pager(n_pal, page), pg_isr=pager(n_isr, page))

    # ------------------------------------------------------------------ leaks
    @app.get("/leaks")
    def leaks():
        page, offset = page_args()
        q, geo_f, status_f, origin_f = (request.args.get(k, "").strip() for k in ("q", "geo", "status", "origin"))
        clauses, args = [], []
        if q:
            clauses.append("(l.title LIKE ? ESCAPE '\\' OR l.description LIKE ? ESCAPE '\\' OR l.actor LIKE ? ESCAPE '\\')")
            args += [_like(q)] * 3
        if status_f:
            clauses.append("l.hidden_content_status = ?")
            args.append(status_f)
        if origin_f in ("live", "backfill"):
            clauses.append("l.origin = ?")
            args.append(origin_f)
        if geo_f:
            clauses.append("(SELECT geo_classification FROM leak_analysis a WHERE a.leak_id = l.id ORDER BY a.analyzed_at DESC, a.id DESC LIMIT 1) = ?")
            args.append(geo_f)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with read() as c:
            total = c.execute(f"SELECT COUNT(*) FROM leaks l {where}", args).fetchone()[0]
            rows = c.execute(f"SELECT l.id, l.title, l.actor, l.published_at, l.origin, l.hidden_content_status, l.needs_manual_attention, l.description, "
                             f"(SELECT geo_classification FROM leak_analysis a WHERE a.leak_id = l.id ORDER BY a.analyzed_at DESC, a.id DESC LIMIT 1) AS geo, "
                             f"(SELECT countries FROM leak_analysis a WHERE a.leak_id = l.id ORDER BY a.analyzed_at DESC, a.id DESC LIMIT 1) AS victim_countries "
                             f"FROM leaks l {where} ORDER BY l.id DESC LIMIT ? OFFSET ?", [*args, PAGE_SIZE, offset]).fetchall()
        return render_template("leaks.html", rows=rows, total=total, page=page, pages=max(1, -(-total // PAGE_SIZE)),
                               q=q, geo=geo_f, status=status_f, origin=origin_f)

    @app.get("/leaks/<int:leak_id>")
    def leak_detail(leak_id):
        with read() as c:
            leak = c.execute("SELECT * FROM leaks WHERE id = ?", (leak_id,)).fetchone()
            if leak is None:
                abort(404)
            raw = c.execute("SELECT hidden_body_text_raw, hidden_links_raw, reply_status, other_links_raw FROM raw_leaks WHERE id = ?", (leak["raw_leak_id"],)).fetchone()
            analyses = c.execute("SELECT * FROM leak_analysis WHERE leak_id = ? ORDER BY analyzed_at DESC, id DESC", (leak_id,)).fetchall()
            deep = c.execute("SELECT * FROM palestine_deep_analysis WHERE leak_id = ?", (leak_id,)).fetchone()
            alerts_ = c.execute("SELECT * FROM alerts WHERE leak_id = ? ORDER BY id DESC", (leak_id,)).fetchall()
            links = c.execute("SELECT l.url, l.found_in, COALESCE(r.effective_verdict, l.final_verdict) AS verdict, r.reason AS review_reason FROM leak_links l LEFT JOIN link_review r ON r.link_id = l.id "
                              "WHERE l.leak_id = ? ORDER BY l.id", (str(leak_id),)).fetchall()
            interactions = c.execute("SELECT * FROM site_interactions WHERE leak_id = ? ORDER BY id", (leak_id,)).fetchall()
            ambiguous = c.execute("SELECT * FROM geo_ambiguous_log WHERE leak_id = ? ORDER BY id", (leak_id,)).fetchall()
        entities, evidence = [], ""
        if deep and deep["affected_entities"]:
            try:
                stored = json.loads(deep["affected_entities"])
                entities, evidence = stored.get("entities", []), stored.get("evidence", "")
            except (ValueError, AttributeError):
                entities = []
        try:
            images = json.loads(leak["images_json"] or "[]")
        except ValueError:
            images = []
        try:                                                       # D-094 (B): the "download link" shown is chosen again from the stored links (file host / cue word), not "the first link"
            stored_links = [urltext.clean_for_display(u) for u in json.loads((raw["other_links_raw"] if raw else None) or "[]") if isinstance(u, str)]
        except ValueError:
            stored_links = []
        download_shown = urltext.pick_download_link(stored_links, leak["description"] or "")
        return render_template("leak.html", download_shown=download_shown, leak=leak, raw=raw, analyses=analyses, deep=deep, entities=entities, evidence=evidence,
                               alerts=alerts_, links=links, images=images, interactions=interactions, ambiguous=ambiguous)

    # ------------------------------------------------------------------ attention / geo review / replies
    @app.get("/attention")
    def attention():
        page, offset = list_page()
        with read() as c:
            rows = c.execute("SELECT id, title, hidden_content_status, reply_note, origin FROM leaks WHERE needs_manual_attention = 1 "
                             f"ORDER BY id DESC LIMIT {LIST_SIZE} OFFSET ?", (offset,)).fetchall()
            total = c.execute("SELECT COUNT(*) FROM leaks WHERE needs_manual_attention = 1").fetchone()[0]
            img_where = "status = 'unreadable' OR signals LIKE '%disagrees%'"
            try:  # D-059: images our layer could not read reliably (durable: read from image_review, not from the shared reply_note); D-063: paged, never truncated silently
                images = c.execute(f"SELECT image_id, leak_id, status, signals FROM image_review WHERE {img_where} ORDER BY image_id DESC LIMIT {LIST_SIZE} OFFSET ?", (offset,)).fetchall()
                images_total = c.execute(f"SELECT COUNT(*) FROM image_review WHERE {img_where}").fetchone()[0]
            except sqlite3.OperationalError:
                images, images_total = [], 0
            try:  # D-063: darknet / odd links the LinkAgent cannot judge need a human (found by tools/agents_full_e2e.py: they were on no page)
                links = c.execute("SELECT id, leak_id, quarantine_kind, COALESCE((SELECT effective_verdict FROM link_review WHERE link_id = leak_links.id), final_verdict) AS final_verdict, substr(url, 1, 120) AS url FROM leak_links WHERE needs_manual_review = 1 OR id IN (SELECT link_id FROM link_review) "
                                  f"ORDER BY id DESC LIMIT {LIST_SIZE} OFFSET ?", (offset,)).fetchall()
                links_total = c.execute("SELECT COUNT(*) FROM leak_links WHERE needs_manual_review = 1 OR id IN (SELECT link_id FROM link_review)").fetchone()[0]
            except sqlite3.OperationalError:
                links, links_total = [], 0
        return render_template("attention.html", rows=rows, pg=pager(max(total, images_total, links_total), page), images=images, images_total=images_total, links=links, links_total=links_total,
                               leaks_total=total)

    @app.get("/geo-review")
    def geo_review():
        page, offset = list_page()
        with read() as c:
            rows = c.execute("SELECT g.*, l.title FROM geo_ambiguous_log g LEFT JOIN leaks l ON l.id = g.leak_id ORDER BY g.id DESC "
                             f"LIMIT {LIST_SIZE} OFFSET ?", (offset,)).fetchall()
            total = c.execute("SELECT COUNT(*) FROM geo_ambiguous_log").fetchone()[0]
        return render_template("geo_review.html", rows=rows, pg=pager(total, page))

    @app.get("/replies")
    def replies():
        page, offset = list_page()
        with read() as c:
            rows = c.execute("SELECT s.*, l.title FROM site_interactions s LEFT JOIN leaks l ON l.id = s.leak_id ORDER BY s.id DESC "
                             f"LIMIT {LIST_SIZE} OFFSET ?", (offset,)).fetchall()
            total = c.execute("SELECT COUNT(*) FROM site_interactions").fetchone()[0]
            caps = {"reason": reply.check_caps(c, real_host=True)}
            queue = [dict(r) for r in c.execute("SELECT id, title, origin, reply_layer FROM leaks WHERE hidden_content_status = 'queued' ORDER BY id LIMIT 100")]
        return render_template("replies.html", rows=rows, caps=caps, queue=queue, pg=pager(total, page),
                               limits={"hour": config.REPLY_MAX_PER_HOUR, "day": config.REPLY_MAX_PER_DAY, "first_hour": config.REPLY_FIRST_HOUR_MAX})

    @app.get("/monitor")
    def monitor():
        """Read-only view of the Live Monitor: no start / stop buttons (those are explicit commands in a terminal)."""
        with read() as c:
            state = scheduler.read_state(c, app.config["DATA_DIR"])
            backfill_page = checkpoints.get(c, "backfill_list_last_page", "-")
            eta = backfill_eta.describe(backfill_eta.estimate(c))
            last = {}
            try:
                last = json.loads(state["last_result"] or "{}")
            except ValueError:
                last = {}
            if not isinstance(last, dict):  # a list / string / number in the checkpoint must not break the page
                last = {"result": str(last)[:300]}
        used_hour, used_day = request_budget.usage(app.config["DATA_DIR"])
        real_n, real_last = request_budget.count_real(app.config["DATA_DIR"])
        real = site_guard.real_site_summary(app.config["DATA_DIR"])
        last_session = site_guard.last_session(app.config["DATA_DIR"])
        with read() as c:
            try:
                recent_runs = [dict(r) for r in c.execute("SELECT id, mode, started_at, finished_at, leaks_found, leaks_new, status FROM scrape_runs ORDER BY id DESC LIMIT 6")]
            except sqlite3.Error:
                recent_runs = []
        return render_template("monitor.html", s=state, last=last, backfill_page=backfill_page, eta=eta, real_n=real_n, real=real, last_session=last_session, recent_runs=recent_runs, used_hour=used_hour, used_day=used_day,
                               caps={"hour": config.READ_MAX_PER_HOUR, "day": config.READ_MAX_PER_DAY},
                               interval=config.LIVE_INTERVAL_SECONDS, jitter=int(config.LIVE_JITTER * 100))

    @app.get("/healthz")
    def healthz():
        return "ok", 200, {"Content-Type": "text/plain; charset=utf-8"}

    return app


def _system_status(app, read):
    data_dir = app.config["DATA_DIR"]
    return {
        "blocked_flag": block_detector.is_blocked(data_dir),
        "pilot_gate_open": site_guard.gate_open(data_dir),
        "pilot_done": (data_dir / site_guard.DONE_FLAG).exists(),
        "reply_switch": config.ENABLE_AUTO_REPLY,
        "kill_reply": config.is_killed("reply"), "kill_backfill": config.is_killed("backfill"), "kill_live": config.is_killed("live"),
        "wordings_approved": reply_variants.is_approved(),
        "hidden_structure_known": reply.structure_known(selectors.load()),
        "llm_chain": list(config.llm_text_chain()), "llm_standby": list(config.llm_standby_models()),
        "sensitive_allowlist": list(config.llm_sensitive_allowlist()),
    }
