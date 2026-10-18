"""Build a SYNTHETIC demo database so the dashboard can be seen populated. Every record is invented; no real data,
no network, no LLM. Never point it at your real database (it refuses an existing file unless --force).

usage: .venv/bin/python tools/make_demo_db.py [--out data/demo/demo.db] [--force]
then:  .venv/bin/python tools/run_dashboard.py --db data/demo/demo.db     (the database FILE; a folder with one .db file also works)
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, db, dedup, reply_filter, watchlist  # noqa: E402

# Each example: the ANALYSIS inputs are hand-written (invented); the reply STATUS and LAYER are NOT: they are produced by the real
# decision function core.reply_filter.decide() from (confirmed matches, generic hint-only matches, geo label, reply interest),
# so a live and a backfill leak with the same inputs always get the same outcome (D-032). 'override' sets a later state
# (revealed / pending) that the pipeline would reach afterwards.
LEAKS = [  # dict per leak
    dict(title="Customer database of a Ramallah online shop (invented)", author="demo_actor_1", origin="live", geo="palestine", conf=0.97, severity=9,
         interest="high", body="85k customer records, emails .ps, phones +970 599 000 111.", override="revealed"),
    dict(title="Bank customer list (invented, alias match)", author="demo_actor_2", origin="live", geo="palestine", conf=0.93, severity=7, interest="high",
         confirmed=["Bank of Palestine"], body="Names and balances of customers of Bank of Palestine (fictional sample)."),
    dict(title="Old dump: university students in Hebron (invented)", author="demo_actor_3", origin="backfill", geo="palestine", conf=0.88, severity=5,
         interest="medium", body="3k students, emails .edu.ps."),
    dict(title="Tel Aviv e-commerce users (invented)", author="demo_actor_4", origin="live", geo="israel_only", conf=0.05, severity=3, interest="low",
         body="40k users, phones 052-0000000, domain example.co.il."),
    dict(title="Old Israeli forum accounts (invented)", author="demo_actor_5", origin="backfill", geo="israel_only", conf=0.05, severity=3, interest="low",
         body="40k Israeli forum accounts, nothing Palestinian."),
    dict(title="Regional bank clients (invented)", author="demo_actor_6", origin="live", geo="ambiguous", conf=0.50, severity=4, interest="medium",
         body="12k clients, +972 numbers, Jerusalem and Amman branches."),
    dict(title="Brazilian game accounts (invented)", author="demo_actor_7", origin="live", geo="not_applicable", conf=0.0, severity=1, interest="low",
         body="300k accounts of a Brazilian game site."),
    dict(title="Ministry staff list (generic name only, invented)", author="demo_actor_8", origin="live", geo="ambiguous", conf=0.40, severity=3, interest="high",
         weak_hint_only=["وزارة الصحة"], body="Employees of a ministry, shekel salaries, Jerusalem office.",
         note="generic name without a strong Palestinian signal: review"),
    dict(title="Escaping demo: <script>alert('demo')</script> & \"quotes\"", author="<b>actor</b>", origin="live", geo="not_applicable", conf=0.0, severity=None,
         interest="low", body="Text with <img src=x onerror=alert(1)> and {{7*7}} shown literally, never executed.", override="pending"),
]


def build(out, force=False):
    out = Path(out)
    if out.exists() and not force:
        raise SystemExit(f"{out} already exists: refusing to touch it (use a new path, or --force for a previous DEMO file)")
    if out.exists():
        out.unlink()
    db.init_db(out)
    conn = db.connect(out)
    site = dedup.ensure_site(conn, base_url="mock")
    ids = []
    for i, item in enumerate(LEAKS, 1):
        match = watchlist.MatchResult(confirmed=item.get("confirmed", []), hints=item.get("weak_hint_only", []), weak_hint_only=item.get("weak_hint_only", []))
        decision = reply_filter.decide(match, item["geo"], item["interest"])
        status, layer = decision.status, decision.layer
        if item.get("override"):
            status, layer = item["override"], (layer if item["override"] == "revealed" else None)
        note = item.get("note")
        title, body = item["title"], item["body"]
        raw_id = conn.execute("INSERT INTO raw_leaks (source_post_id, title_raw, body_text_raw, author_raw, reply_status) VALUES (?,?,?,?,?)",
                              (f"demo-{i}", title, body, item["author"], "succeeded" if status == "revealed" else "not_attempted")).lastrowid
        lid = conn.execute("INSERT INTO leaks (site_id, external_id, raw_leak_id, title, description, actor, published_at, raw_url, download_link, images_json, "
                           "hidden_content_status, origin, reply_layer, needs_manual_attention, reply_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (site, f"demo-{i}", raw_id, title, body, item["author"], f"2026-10-{10 + i:02d} 12:00:00", f"http://127.0.0.1:8765/Thread-Synthetic-{i}",
                            "http://example.invalid/demo/file.zip", json.dumps(["http://example.invalid/demo/img.png"]), status, item["origin"], layer,
                            1 if note else 0, note)).lastrowid
        ids.append(lid)
        geo, conf = item["geo"], item["conf"]
        conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, severity_score, geo_classification, palestine_confidence, israel_signal_flag, "
                     "summary, palestine_reasoning, evidence, model_used, analyzed_at) VALUES (?, 'preliminary', 'customer data', ?, ?, ?, ?, 'Invented summary.', "
                     "'Invented reasoning.', ?, 'demo', ?)", (lid, item["severity"], geo, conf, int(geo in ("israel_only", "ambiguous")), body[:40], f"2026-10-{10 + i:02d} 12:05:00"))
        conn.execute("INSERT INTO leak_links (leak_id, found_in, url, discovered_at) VALUES (?, 'visible', 'http://example.invalid/demo/file.zip', 1)", (str(lid),))
        if geo == "ambiguous":
            conn.execute("INSERT INTO geo_ambiguous_log (leak_id, created_at, source, palestine_confidence, israel_signal_confidence, evidence) VALUES (?, '2026-10-20 12:06:00', ?, ?, 0.5, ?)",
                         (lid, "reply_decision" if note else "classification", conf, note or "Palestine and Israel signals of similar strength"))
    pal = ids[0]
    conn.execute("UPDATE raw_leaks SET hidden_body_text_raw = 'Invented revealed part: contact list with +970 599 111 222.', hidden_links_raw = ? WHERE source_post_id = 'demo-1'",
                 (json.dumps({"links": ["http://example.invalid/demo/hidden.zip"], "images": []}),))
    conn.execute("UPDATE leaks SET description = description || char(10) || char(10) || '[hidden content]' || char(10) || 'Invented revealed part: contact list with +970 599 111 222.' WHERE id = ?", (pal,))
    conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, severity_score, geo_classification, palestine_confidence, summary, evidence, model_used, analyzed_at) "
                 "VALUES (?, 'full', 'customer data', 9, 'palestine', 0.98, 'Invented full-pass summary.', 'contact list with +970 599 111 222', 'demo', '2026-10-21 09:00:00')", (pal,))
    conn.execute("INSERT INTO palestine_deep_analysis (leak_id, cause_analysis, impact_analysis, affected_entities, created_at) VALUES (?, ?, ?, ?, '2026-10-21 09:05:00')",
                 (pal, "Probably a misconfigured database (invented).", "Customers of a small shop exposed (invented).",
                  json.dumps({"entities": [{"name": "Invented Ramallah Shop", "type": "company", "country": "Palestine"}], "evidence": "contact list with +970 599 111 222"})))
    for lid, severity, state in ((ids[0], "critical", "new"), (ids[1], "normal", "seen"), (ids[2], "normal", "confirmed")):
        conn.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at, state, acknowledged) VALUES (?, 'palestine_leak', ?, ?, '2026-10-21 09:10:00', ?, ?)",
                     (lid, severity, "Palestinian leak detected: demo", state, int(state != "new")))
    conn.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (NULL, 'session_expired', 'normal', 'Demo system alert: session expired', '2026-10-21 10:00:00')")
    conn.execute("INSERT INTO site_interactions (site_id, leak_id, thread_id, action_type, reply_variant, performed_at, status) VALUES (?, ?, 'demo-1', 'reply', 'Thanks for sharing.', '2026-10-21 08:50:00', 'success')", (site, pal))
    conn.execute("INSERT INTO model_health (model, consecutive_failures, status, cooldown_until, last_error) VALUES ('nvidia/nemotron-3-super-120b-a12b', 0, 'healthy', 0, NULL)")
    conn.execute("INSERT INTO model_health (model, consecutive_failures, status, cooldown_until, last_error) VALUES ('nvidia/nemotron-3-ultra-550b-a55b', 3, 'unhealthy', 0, 'HTTP 503 (demo)')")
    conn.execute("INSERT INTO checkpoints (key, value, updated_at) VALUES ('backfill_list_last_page', '12', '2026-10-20 00:00:00')")
    conn.commit()
    conn.close()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(config.DATA_DIR / "demo" / "demo.db"))
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    out = build(args.out, args.force)
    print(f"synthetic demo database written: {out}")
    print(f"view it with: .venv/bin/python tools/run_dashboard.py --db {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
