"""Build a SYNTHETIC demo database so the dashboard can be seen populated. Every record is invented; no real data,
no network, no LLM. Never point it at your real database (it refuses an existing file unless --force).

usage: .venv/bin/python tools/make_demo_db.py [--out data/demo/demo.db] [--force]
then:  .venv/bin/python tools/run_dashboard.py --db data/demo/demo.db --data-dir data/demo
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, db, dedup  # noqa: E402

LEAKS = [  # (title, author, body, geo, conf, status, origin, layer, severity, attention_note)
    ("Customer database of a Ramallah online shop (invented)", "demo_actor_1", "85k customer records, emails .ps, phones +970 599 000 111.", "palestine", 0.97, "revealed", "live", "b_palestine", 9, None),
    ("Bank customer list (invented, alias match)", "demo_actor_2", "Names and balances of customers of Bank of Palestine (fictional sample).", "palestine", 0.93, "queued", "live", "a_confirmed", 7, None),
    ("Old dump: university students in Hebron (invented)", "demo_actor_3", "3k students, emails .edu.ps.", "palestine", 0.88, "queued", "backfill", "b_palestine", 5, None),
    ("Tel Aviv e-commerce users (invented)", "demo_actor_4", "40k users, phones 052-0000000, domain example.co.il.", "israel_only", 0.05, "queued", "live", "c_israel_only", 3, None),
    ("Old Israeli forum accounts (invented)", "demo_actor_5", "Israeli forum accounts, nothing Palestinian.", "israel_only", 0.10, "skipped_low_interest", "backfill", "archive", 2, None),
    ("Regional bank clients (invented)", "demo_actor_6", "12k clients, +972 numbers, Jerusalem and Amman branches.", "ambiguous", 0.50, "queued", "live", "b_lenient", 4, None),
    ("Brazilian game accounts (invented)", "demo_actor_7", "300k accounts of a Brazilian game site.", "not_applicable", 0.00, "skipped_low_interest", "live", "archive", 1, None),
    ("Ministry staff list (generic name only, invented)", "demo_actor_8", "Employees of a ministry, shekel salaries, Jerusalem office.", "ambiguous", 0.40, "skipped_low_interest", "live", "archive", 3, "generic name without a strong Palestinian signal: review"),
    ("Escaping demo: <script>alert('demo')</script> & \"quotes\"", "<b>actor</b>", "Text with <img src=x onerror=alert(1)> and {{7*7}} shown literally, never executed.", "not_applicable", 0.0, "pending", "live", None, None, None),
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
    for i, (title, actor, body, geo, conf, status, origin, layer, severity, note) in enumerate(LEAKS, 1):
        raw_id = conn.execute("INSERT INTO raw_leaks (source_post_id, title_raw, body_text_raw, author_raw, reply_status) VALUES (?,?,?,?,?)",
                              (f"demo-{i}", title, body, actor, "succeeded" if status == "revealed" else "not_attempted")).lastrowid
        lid = conn.execute("INSERT INTO leaks (site_id, external_id, raw_leak_id, title, description, actor, published_at, raw_url, download_link, images_json, "
                           "hidden_content_status, origin, reply_layer, needs_manual_attention, reply_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (site, f"demo-{i}", raw_id, title, body, actor, f"2026-10-{10 + i:02d} 12:00:00", f"http://127.0.0.1:8765/Thread-Synthetic-{i}",
                            "http://example.invalid/demo/file.zip", json.dumps(["http://example.invalid/demo/img.png"]), status, origin, layer,
                            1 if note else 0, note)).lastrowid
        ids.append(lid)
        conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, severity_score, geo_classification, palestine_confidence, israel_signal_flag, "
                     "summary, palestine_reasoning, evidence, model_used, analyzed_at) VALUES (?, 'preliminary', 'customer data', ?, ?, ?, ?, 'Invented summary.', "
                     "'Invented reasoning.', ?, 'demo', ?)", (lid, severity, geo, conf, int(geo in ("israel_only", "ambiguous")), body[:40], f"2026-10-{10 + i:02d} 12:05:00"))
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
    print(f"view it with: .venv/bin/python tools/run_dashboard.py --db {out} --data-dir {Path(out).parent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
