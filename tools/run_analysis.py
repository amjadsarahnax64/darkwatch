"""Run the preliminary analysis + geo label + reply decision on stored leaks (manual start).

  --demo-synthetic   build a TEMP database with 6 invented leaks (no real data) and analyse it through the real
                     proxy on 8080 (client only). Prints labels/decisions only. Use it for the owner's manual check.
  --db PATH          analyse the leaks of that database that have no preliminary analysis yet (--limit N).
Real leak text is always sent as sensitive (D-017): allow-listed model only; if it is down the leak stays
un-analysed and the next run picks it up.
"""
import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import block_detector, config, db, dedup, leak_analyzer, watchlist  # noqa: E402
from scripts import seed_watchlist  # noqa: E402

SYNTHETIC = [  # (label, origin, title, body)  -- all invented
    ("palestinian", "live", "Customer database of a Ramallah online shop (fictional)",
     "85k records, emails @shop-example.ps, phones +970 599 000 111, prices in shekel, West Bank deliveries."),
    ("israeli only", "live", "Tel Aviv e-commerce users (fictional)", "40k users, phones 052-0000000, domain example.co.il, Haifa and Tel Aviv addresses."),
    ("ambiguous", "live", "Regional bank clients (fictional)", "12k clients, +972 numbers, branches in Jerusalem, Tel Aviv and Amman, nationality not stated."),
    ("unrelated", "live", "Brazilian gaming accounts (fictional)", "300k accounts of a Brazilian game site, hashed passwords, 0.1 BTC."),
    ("confirmed alias", "live", "Paltel employee list (fictional sample)", "Internal contact list of paltel staff, names and extensions."),
    ("old backfill palestinian", "backfill", "Old dump: Hebron university students (fictional)", "3k students of a university in Hebron, emails .edu.ps."),
]


def demo(db_path):
    db.init_db(db_path)
    seed_watchlist.seed(db_path)
    conn = db.connect(db_path)
    site = dedup.ensure_site(conn)
    for i, (_, origin, title, body) in enumerate(SYNTHETIC, 1):
        conn.execute("INSERT INTO leaks (site_id, external_id, title, description, origin) VALUES (?,?,?,?,?)", (site, f"demo-{i}", title, body, origin))
    conn.commit()
    return conn


def report(conn, labels=None):
    print(f"{'#':>2} {'sample':26} {'origin':9} {'geo':15} {'p_conf':>6} {'status':22} layer")
    for r in conn.execute("SELECT l.id, l.origin, l.hidden_content_status s, l.reply_layer layer, a.geo_classification g, a.palestine_confidence c "
                          "FROM leaks l LEFT JOIN leak_analysis a ON a.leak_id = l.id AND a.pass_type='preliminary' ORDER BY l.id"):
        name = labels[r["id"] - 1] if labels else ""
        conf = f"{r['c']:.2f}" if r["c"] is not None else "-"
        print(f"{r['id']:>2} {name:26} {r['origin']:9} {str(r['g']):15} {conf:>6} {r['s']:22} {r['layer']}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo-synthetic", action="store_true")
    ap.add_argument("--db")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--analysis-only", action="store_true", help="D-107: analyse the STORED leaks with the local text models even while BLOCKED.flag exists. Refuses any KILL_*.flag and every code path that can reach the site")
    ap.add_argument("--full", action="store_true", help="with --demo-synthetic: also reveal two demo leaks (invented hidden part) and run the FULL pass + Palestine pipeline")
    args = ap.parse_args(argv)
    if args.demo_synthetic:
        path = Path(tempfile.mkdtemp(prefix="dw_demo_")) / "demo.db"
        conn = demo(path)
        labels = [s[0] for s in SYNTHETIC]
    elif args.db:
        db.migrate_if_needed(args.db)
        conn, labels = db.connect(args.db), None
    else:
        print("nothing to do: pass --demo-synthetic or --db PATH")
        return 0
    if args.analysis_only:
        from core import analysis_mode
        analysis_mode.enable()
        print("ANALYSIS-ONLY: BLOCKED.flag is ignored for the local text analysis; any KILL_*.flag still stops it; no site request is possible in this process")
    print(f"proxy {config.LLM_PROXY_URL}; sensitive allow-list {', '.join(config.llm_sensitive_allowlist())}")
    data_dir = Path(args.db).parent if args.db else None  # the flags of the database's own folder (L5-14)
    try:
        return _run(args, conn, labels, data_dir)
    except block_detector.BlockedError as exc:
        print("STOPPED:", type(exc).__name__, "- BLOCKED.flag or a KILL_*.flag exists (use --analysis-only to ignore BLOCKED.flag for local analysis); no further leak text is sent")
        return 2


def _run(args, conn, labels, data_dir):
    result = leak_analyzer.run_preliminary(conn, watchlist.load_entries(conn), limit=args.limit, data_dir=data_dir)
    print(f"analyzed={result.analyzed} failed={len(result.failed)} unavailable={len(result.unavailable)} "
          f"queued={result.queued} archived={result.archived} stopped={result.stopped_reason}")
    for lid, reason in result.failed:
        print(f"  failed leak {lid}: {reason}")
    report(conn, labels)
    if args.full and args.demo_synthetic:
        hidden = {2: "\n\n[hidden content]\nThe revealed part lists customer contacts with +970 599 111 222 and mail @tel-aviv-store-example.ps, "
                     "so the shop also ships to Ramallah.",
                  3: "\n\n[hidden content]\nThe revealed part is a plain list of Israeli customers, nothing else."}
        for lid, extra in hidden.items():
            conn.execute("UPDATE leaks SET description = description || ?, hidden_content_status = 'revealed' WHERE id = ?", (extra, lid))
        conn.commit()
        full = leak_analyzer.run_full(conn, watchlist.load_entries(conn), data_dir=data_dir)
        print(f"full pass: analyzed={full.analyzed} failed={len(full.failed)} unavailable={len(full.unavailable)} stopped={full.stopped_reason}")
        for lid, reason in full.failed:
            print(f"  failed leak {lid}: {reason}")
        print("palestine alerts:", [tuple(r) for r in conn.execute("SELECT leak_id, severity FROM alerts WHERE alert_type = 'palestine_leak'")])
        print("deep-analysis rows:", conn.execute("SELECT COUNT(*) FROM palestine_deep_analysis").fetchone()[0])
        for r in conn.execute("SELECT leak_id, pass_type, geo_classification g, palestine_confidence c FROM leak_analysis WHERE pass_type = 'full'"):
            print(f"  leak {r['leak_id']} full pass: {r['g']} {r['c']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
