"""Dashboard tests against a REAL server on DASHBOARD_PORT (8090) with real HTTP requests; injection payloads everywhere."""
import json
import re
import sqlite3

import pytest
import requests
from bs4 import BeautifulSoup

from core import alert_states, block_detector, db, dedup
from dashboard import server

PAYLOADS = [
    '<script>alert("xss1")</script>', '"><img src=x onerror=alert("xss2")>', "javascript:alert('xss3')", "<svg/onload=alert('xss4')>",
    "'; DROP TABLE leaks;--", "{{7*7}} ${7*7} {%raw%}", "<a href='http://evil.example/steal'>click me</a>", "<iframe src=//evil.example></iframe>",
    "</pre><script>alert('xss5')</script>", "../../etc/passwd<img src=x onerror=alert(6)>.png", "‮<b>rtl</b>",
]
PAGES = ["/", "/alerts", "/urgent", "/leaks", "/leaks?q=x", "/attention", "/geo-review", "/replies"]


def pl(i):
    return PAYLOADS[i % len(PAYLOADS)]


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    base = tmp_path_factory.mktemp("dash")
    path = base / "dash.db"
    db.init_db(path)
    c = db.connect(path)
    site = dedup.ensure_site(c)
    ids = {}
    for name, geo_label, status in (("pal", "palestine", "revealed"), ("isr", "israel_only", "queued"), ("amb", "ambiguous", "pending"), ("none", "not_applicable", "skipped_low_interest")):
        n = len(ids)
        c.execute("INSERT INTO raw_leaks (source_post_id, title_raw, hidden_body_text_raw, hidden_links_raw, reply_status) VALUES (?,?,?,?, 'succeeded')",
                  (f"t-{n}", pl(n), pl(n + 1), json.dumps({"links": [pl(n + 2)], "images": [pl(n + 3)]})))
        raw_id = c.execute("SELECT id FROM raw_leaks WHERE source_post_id = ?", (f"t-{n}",)).fetchone()[0]
        lid = c.execute("INSERT INTO leaks (site_id, external_id, raw_leak_id, title, description, actor, raw_url, download_link, images_json, "
                        "hidden_content_status, origin, needs_manual_attention, reply_note, published_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (site, f"t-{n}", raw_id, f"{name} {pl(n)}", pl(n + 4) + "\n" + pl(n + 5), pl(n + 6), pl(n + 7), pl(n + 8),
                         json.dumps([pl(n + 9), pl(n + 10)]), status, "backfill" if name == "isr" else "live", 1, pl(n + 1), "2026-01-01 00:00:00")).lastrowid
        ids[name] = lid
        c.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, severity_score, geo_classification, palestine_confidence, israel_signal_flag, "
                  "summary, palestine_reasoning, evidence, companies_mentioned, countries, data_types, matched_watchlist_terms, model_used, analyzed_at) "
                  "VALUES (?, 'preliminary', ?, 5, ?, 0.9, 0, ?, ?, ?, ?, ?, ?, ?, ?, '2026-01-02 00:00:00')",
                  (lid, pl(n), geo_label, pl(n + 1), pl(n + 2), pl(n + 3), json.dumps([pl(n + 4)]), json.dumps([pl(n + 5)]), json.dumps([pl(n + 6)]),
                   json.dumps([pl(n + 7)]), pl(n + 8)))
        c.execute("INSERT INTO leak_links (leak_id, found_in, url, discovered_at) VALUES (?, 'visible', ?, 1)", (str(lid), pl(n + 2)))
        c.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) VALUES (?,?,?,?,?,?, 'success')",
                  (site, lid, f"th-{n}", "reply", pl(n + 3), "2026-01-03 00:00:00"))
        c.execute("INSERT INTO geo_ambiguous_log (leak_id, created_at, source, palestine_confidence, israel_signal_confidence, evidence) VALUES (?, '2026-01-04', 'classification', 0.5, 0.5, ?)",
                  (lid, pl(n + 4)))
    c.execute("INSERT INTO palestine_deep_analysis (leak_id, cause_analysis, impact_analysis, affected_entities, created_at) VALUES (?,?,?,?, '2026-01-05')",
              (ids["pal"], pl(0), pl(1), json.dumps({"entities": [{"name": pl(2), "type": pl(3), "country": pl(4)}], "evidence": pl(5)})))
    c.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (?, 'palestine_leak', 'critical', ?, '2026-01-06')", (ids["pal"], pl(6)))
    c.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (NULL, 'system_block', 'critical', ?, '2026-01-07')", (pl(7),))
    c.execute("INSERT INTO model_health (model, consecutive_failures, status, last_error) VALUES (?, 3, 'unhealthy', ?)", (pl(8), pl(9)))
    c.commit()
    c.close()
    return path, base, ids


@pytest.fixture(scope="module")
def dash(seeded):
    path, base, _ = seeded
    try:
        running = server.RunningDashboard(path, base, port=8090)  # the real default port
    except (OSError, SystemExit):                                       # build_server turns a busy port into SystemExit
        running = server.RunningDashboard(path, base, port=0)  # 8090 busy (the owner's own dashboard): any free local port
    with running as d:
        yield d


def get(dash, path, **kw):
    return requests.get(dash.url + path, timeout=10, **kw)


def audit_html(html):
    """Structural XSS check: leak text may never become markup, script, handler or an external reference."""
    soup = BeautifulSoup(html, "html.parser")
    assert not soup.find_all(["script", "iframe", "object", "embed", "svg", "img", "base"]), "active element in page"
    for tag in soup.find_all(True):
        for attr, value in tag.attrs.items():
            assert not attr.lower().startswith("on"), f"event handler {attr} on <{tag.name}>"
            value = " ".join(value) if isinstance(value, list) else str(value)
            assert "javascript:" not in value.lower(), f"javascript: URL in <{tag.name} {attr}>"
    for tag in soup.find_all(["a", "link", "form"]):
        target = tag.get("href") or tag.get("action") or ""
        assert target == "" or target.startswith("/") or target.startswith("?"), f"non-local reference {target!r}"
    return soup


@pytest.mark.parametrize("path", PAGES)
def test_every_page_escapes_every_leak_text(dash, seeded, path):
    resp = get(dash, path)
    assert resp.status_code == 200
    html = resp.text
    audit_html(html)
    assert "<script" not in html.lower()
    assert "onerror=" not in re.sub(r"&lt;.*?&gt;", "", html)  # a handler name may only appear inside escaped text


def test_detail_page_shows_the_payloads_only_as_escaped_text(dash, seeded):
    _, _, ids = seeded
    for name, lid in ids.items():
        html = get(dash, f"/leaks/{lid}").text
        audit_html(html)
        assert "&lt;script&gt;" in html or "&lt;svg" in html  # the payload text is visible, harmless
        assert "<script" not in html.lower() and "<svg" not in html.lower() and "<iframe" not in html.lower()
        assert 'href="http' not in html and "href='http" not in html  # no clickable absolute link from leak data
        assert "{{7*7}}" in html or name != "pal"  # template syntax is shown literally, never evaluated


def test_links_and_download_links_are_plain_text_never_anchors(dash, seeded):
    _, _, ids = seeded
    soup = audit_html(get(dash, f"/leaks/{ids['pal']}").text)
    hrefs = [a.get("href") for a in soup.find_all("a")]
    assert all(h.startswith("/") for h in hrefs)
    assert soup.find_all("code")  # links are rendered inside <code> as text


def test_security_headers_and_offline(dash):
    resp = get(dash, "/")
    csp = resp.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src" not in csp and "http" not in csp.replace("'self'", "")
    assert resp.headers["X-Content-Type-Options"] == "nosniff" and resp.headers["Cache-Control"] == "no-store"
    css = get(dash, "/static/style.css")
    assert css.status_code == 200 and "http://" not in css.text and "https://" not in css.text and "@import" not in css.text


def test_only_loopback_host_names_are_served(dash):
    assert get(dash, "/", headers={"Host": "evil.example"}).status_code == 400  # DNS-rebinding protection
    assert get(dash, "/", headers={"Host": f"localhost:{dash.port}"}).status_code == 200


def test_bind_rules():
    for bad_host in ("0.0.0.0", "192.168.1.10", "evil.example", "::"):
        with pytest.raises(server.BadBind):
            server.build_server(host=bad_host, port=8090)
    for bad_port in (8080, 8081):
        with pytest.raises(server.BadBind):
            server.build_server(port=bad_port)
    with pytest.raises(server.BadBind):
        server.resolve_port("8081")


def test_default_port_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("DASHBOARD_PORT", "8123")
    assert server.resolve_port() == 8123
    monkeypatch.delenv("DASHBOARD_PORT")
    assert server.resolve_port() == 8090


def test_urgent_page_separates_palestine_from_israel_only_and_hides_ambiguous(dash, seeded):
    _, _, ids = seeded
    soup = audit_html(get(dash, "/urgent").text)
    pal, isr = soup.find(id="palestine-section"), soup.find(id="israel-only-section")
    assert f"/leaks/{ids['pal']}" in str(pal) and f"/leaks/{ids['isr']}" not in str(pal)
    assert f"/leaks/{ids['isr']}" in str(isr) and f"/leaks/{ids['pal']}" not in str(isr)
    assert f"/leaks/{ids['amb']}" not in soup.get_text() and f"/leaks/{ids['amb']}" not in str(soup)  # geo ambiguous is never urgent
    assert not isr.find_all(class_=re.compile("alert|banner|sev-"))  # decision 6: no alert or banner styling for israel_only
    assert soup.find(class_="blocked-banner") is None


def test_alerts_page_has_separate_sections_states_and_filter(dash, seeded):
    soup = audit_html(get(dash, "/alerts").text)
    assert soup.find(id="palestine-alerts") and soup.find(id="system-alerts")
    assert "palestine_leak" not in str(soup.find(id="system-alerts")) and "system_block" in str(soup.find(id="system-alerts"))
    for state in alert_states.STATES:
        assert f'value="{state}"' in str(soup)
    assert "new" in get(dash, "/alerts?state=new").text and get(dash, "/alerts?state=bogus").status_code == 200


def test_alert_state_change_needs_csrf_and_a_valid_state(dash, seeded):
    path, _, ids = seeded
    html = get(dash, "/alerts").text
    token = re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)
    alert_id = int(re.search(r"/alerts/(\d+)/state", html).group(1))
    assert requests.post(f"{dash.url}/alerts/{alert_id}/state", data={"state": "seen"}, allow_redirects=False).status_code == 403
    assert requests.post(f"{dash.url}/alerts/{alert_id}/state", data={"state": "seen", "csrf": "0" * 64}, allow_redirects=False).status_code == 403
    assert requests.post(f"{dash.url}/alerts/{alert_id}/state", data={"state": "bogus", "csrf": token}, allow_redirects=False).status_code == 400
    assert requests.post(f"{dash.url}/alerts/999999/state", data={"state": "seen", "csrf": token}, allow_redirects=False).status_code == 404
    state = lambda: sqlite3.connect(path).execute("SELECT state, acknowledged FROM alerts WHERE id = ?", (alert_id,)).fetchone()  # noqa: E731
    assert state() == ("new", 0)
    ok = requests.post(f"{dash.url}/alerts/{alert_id}/state", data={"state": "confirmed", "csrf": token}, allow_redirects=False)
    assert ok.status_code == 303 and state() == ("confirmed", 1)
    requests.post(f"{dash.url}/alerts/{alert_id}/state", data={"state": "new", "csrf": token})
    assert state() == ("new", 0)


def test_get_requests_never_change_the_database(dash, seeded):
    path, _, _ = seeded

    def snapshot():
        c = sqlite3.connect(path)
        return {t: c.execute(f"SELECT COUNT(*), COALESCE(SUM(LENGTH(CAST(rowid AS TEXT))), 0) FROM {t}").fetchone() for t in
                ("leaks", "raw_leaks", "alerts", "leak_analysis", "site_interactions", "geo_ambiguous_log", "checkpoints", "leak_links")}
    before = snapshot()
    for page in PAGES + ["/healthz"]:
        get(dash, page)
    assert snapshot() == before


def test_blocked_banner_appears_on_every_page_and_its_text_is_escaped(dash, seeded):
    _, base, _ = seeded
    flag = base / "BLOCKED.flag"
    flag.write_text("source=mock\nreason=" + PAYLOADS[0] + "\n")
    try:
        for page in PAGES:
            soup = audit_html(get(dash, page).text)
            assert soup.find(class_="blocked-banner") is not None and "BLOCK DETECTED" in soup.get_text()
            assert "&lt;script&gt;" in get(dash, page).text
        assert "PRESENT" in get(dash, "/").text
    finally:
        flag.unlink()
    assert get(dash, "/").text.count("blocked-banner") == 0


def test_overview_shows_status_and_the_alert_states(dash):
    text = get(dash, "/").text
    for needle in ("Pilot gate", "Auto-reply switch", "Hidden-content structure known", "Real leak text may go only to", "new:", "confirmed:", "false_positive:"):
        assert needle in text


def test_leak_filters_and_search_are_parameterized(dash):
    assert get(dash, "/leaks?q=" + requests.utils.quote("'; DROP TABLE leaks;--")).status_code == 200
    assert get(dash, "/leaks?geo=palestine&status=revealed&origin=live").status_code == 200
    assert get(dash, "/leaks?page=abc").status_code == 200 and get(dash, "/leaks/999999").status_code == 404


def test_dashboard_package_has_no_write_sql():
    import pathlib
    for path in pathlib.Path(server.__file__).parent.rglob("*.py"):
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER)\b", path.read_text()), path.name


def test_alert_states_migration_note_and_validation(tmp_path):
    old = tmp_path / "old.db"
    c = sqlite3.connect(old)
    c.executescript("CREATE TABLE alerts (id INTEGER PRIMARY KEY, leak_id INTEGER, alert_type TEXT, severity TEXT, message TEXT, "
                    "created_at DATETIME, acknowledged BOOLEAN NOT NULL DEFAULT 0); INSERT INTO alerts (alert_type, severity, message) VALUES ('system_block','critical','m');")
    c.commit()
    c.close()
    db.init_db(old)
    db.init_db(old)  # idempotent
    conn = db.connect(old)
    assert conn.execute("SELECT state FROM alerts").fetchone()[0] == "new"
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE alerts SET state = 'bogus'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("INSERT INTO alerts (alert_type, severity, state) VALUES ('system_block', 'normal', 'bogus')")
    conn.rollback()  # release the failed statement's transaction before the dashboard-side writer runs
    assert alert_states.set_state(old, 1, "seen", "checked") and conn.execute("SELECT state, acknowledged, state_note FROM alerts").fetchone()[:] == ("seen", 1, "checked")
    with pytest.raises(ValueError):
        alert_states.set_state(old, 1, "bogus")


# ---------------------------------------------------------------- audit follow-ups (D-041) ----------------------------
def test_urgent_view_stays_fast_on_a_large_archive(tmp_path):
    import time
    path = tmp_path / "big.db"
    db.init_db(path)
    c = db.connect(path)
    site = dedup.ensure_site(c)
    c.executemany("INSERT INTO leaks (site_id, external_id, title) VALUES (?,?,?)", [(site, f"t-{i}", f"leak {i}") for i in range(20000)])
    c.executemany("INSERT INTO leak_analysis (leak_id, pass_type, geo_classification, palestine_confidence, analyzed_at) VALUES (?, 'preliminary', 'palestine', 0.9, '2026-01-01')",
                  [(i + 1,) for i in range(20000)])
    c.commit()
    started = time.time()
    count = c.execute("SELECT COUNT(*) FROM urgent_leaks WHERE geo_classification = 'palestine'").fetchone()[0]
    assert count == 20000 and time.time() - started < 3.0  # was quadratic (35 s for 5000 rows) before the composite index


def test_huge_page_number_and_odd_csrf_values_do_not_crash(dash):
    assert get(dash, "/leaks?page=" + "9" * 40).status_code == 200
    assert get(dash, "/leaks?page=-7").status_code == 200
    resp = requests.post(f"{dash.url}/alerts/1/state", data={"state": "seen", "csrf": "é中文"}, allow_redirects=False)
    assert resp.status_code == 403


def test_cross_origin_posts_are_refused_even_with_a_valid_token(dash):
    html = get(dash, "/alerts").text
    token = re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)
    alert_id = re.search(r"/alerts/(\d+)/state", html).group(1)
    url = f"{dash.url}/alerts/{alert_id}/state"
    for headers in ({"Origin": "http://evil.example"}, {"Origin": "http://127.0.0.1:1"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
        assert requests.post(url, data={"state": "seen", "csrf": token}, headers=headers, allow_redirects=False).status_code == 403, headers
    same = {"Origin": dash.url, "Sec-Fetch-Site": "same-origin"}
    assert requests.post(url, data={"state": "new", "csrf": token}, headers=same, allow_redirects=False).status_code == 303


def test_a_malformed_timestamp_does_not_break_the_replies_page_or_the_caps(seeded, dash):
    path, _, _ = seeded
    c = sqlite3.connect(path)
    c.execute("INSERT INTO site_interactions (site_id, thread_id, action_type, reply_variant, performed_at, status) VALUES (1, 'bad-ts', 'reply', 'x', 'not a date', 'success')")
    c.commit()
    try:
        assert get(dash, "/replies").status_code == 200
    finally:
        c.execute("DELETE FROM site_interactions WHERE thread_id = 'bad-ts'")
        c.commit()


def test_nul_bytes_from_leak_data_never_reach_the_html(seeded, dash):
    path, _, ids = seeded
    c = sqlite3.connect(path)
    c.execute("UPDATE leaks SET title = ? WHERE id = ?", ("nul\x00byte", ids["none"]))
    c.commit()
    assert "\x00" not in get(dash, f"/leaks/{ids['none']}").text and "\x00" not in get(dash, "/leaks").text


# ---------------------------------------------------------------- phase 12: the monitor page (read only) -----------------------
def test_monitor_page_is_read_only_and_shows_the_state(dash, seeded):
    from core import checkpoints, request_budget, scheduler
    path, base, _ = seeded
    conn = db.connect(path)
    for key, value in (("monitor_last_cycle_at", "2026-10-18 10:00:00"), ("monitor_next_cycle_at", "1800000000"), ("monitor_cycles", "7"),
                       ("monitor_last_error", PAYLOADS[0]), ("monitor_stop_reason", PAYLOADS[3]),
                       ("monitor_last_result", json.dumps({"live_new": 2, "note": PAYLOADS[1]}))):
        checkpoints.set(conn, key, value)
    for _ in range(3):
        request_budget.charge(base)
    resp = get(dash, "/monitor")
    assert resp.status_code == 200
    soup = audit_html(resp.text)
    assert not soup.find_all(["form", "button", "input"])  # no start / stop controls, nothing to click
    text = soup.get_text(" ")
    assert "Running now" in text and "no" in text and "2026-10-18 10:00:00" in text and "3 / 120" in text
    assert "&lt;script&gt;" in resp.text and "<script" not in resp.text.lower()  # the error text is escaped
    assert "/monitor" in get(dash, "/").text


def test_monitor_page_shows_running_when_the_lock_is_held(dash, seeded):
    from core import scheduler
    _, base, _ = seeded
    holder = scheduler.Monitor(base, None, None)
    holder.acquire()
    try:
        assert "YES" in get(dash, "/monitor").text
    finally:
        holder.release()
    assert "YES" not in get(dash, "/monitor").text.split("Running now")[1].split("</tr>")[0]


@pytest.mark.parametrize("garbage", ["abc", "nan", "inf", "-5", "1e999", "[1, 2]", "\"text\"", "{\"a\": [1]}", "7"])
def test_monitor_page_survives_garbage_checkpoint_values(dash, seeded, garbage):
    from core import checkpoints
    path, _, _ = seeded
    conn = db.connect(path)
    for key in ("monitor_heartbeat", "monitor_next_cycle_at", "monitor_last_result", "monitor_cycles", "monitor_last_cycle_at"):
        checkpoints.set(conn, key, garbage)
    assert get(dash, "/monitor").status_code == 200
    assert get(dash, "/").status_code == 200
