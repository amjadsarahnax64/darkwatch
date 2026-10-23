"""Phase 14 evaluation metrics, READ-ONLY (D-070).

  .venv/bin/python tools/evaluate.py --source-kind synthetic --db PATH [--labels labels.csv] [--results-csv results.csv] [--summary-json summary.json] [--json]

* The DB is never opened in place: it is COPIED (db + -wal + -shm) to a temp dir and the copy is opened with PRAGMA query_only=ON.
  The input files are only read. Nothing is written except to stdout (and the temp copy, deleted at the end). No network, no .env, no model call.
* `--source-kind` is REQUIRED and is printed in a banner above every number: synthetic | mock | real. The tool never decides it for you; it only warns
  when the hosts in raw_leaks look like the opposite of what you declared.
* A metric whose input is missing says NOT COMPUTABLE with the reason. Nothing is invented, nothing is filled with a default.
* Precision / recall need a labelled sample (`--labels`, CSV with columns leak_id,expected_palestine[0/1]); without it they are NOT COMPUTABLE.
  `--labels-template` prints a CSV (leak_id,title,expected_palestine) for the owner to fill by hand.
"""
import argparse
import csv
import json
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

SOURCE_KINDS = ("synthetic", "mock", "real")
MIN_LABELLED = 30  # below this a precision / recall figure is printed with a "too small to quote" warning
LATEST = ("SELECT a.* FROM leak_analysis a WHERE a.id = (SELECT id FROM leak_analysis WHERE leak_id = a.leak_id "
          "ORDER BY analyzed_at DESC, id DESC LIMIT 1)")


def copy_db(src, workdir):
    """Copy the DB and its WAL / SHM side files, return the path of the copy. The source is only read."""
    src = Path(src)
    if not src.is_file():
        raise SystemExit(f"database not found: {src}")
    dst = Path(workdir) / "copy.db"
    shutil.copy2(src, dst)
    for suffix in ("-wal", "-shm"):
        side = Path(str(src) + suffix)
        if side.is_file():
            shutil.copy2(side, Path(str(dst) + suffix))
    return dst


def open_copy(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}


def columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def counter(conn, sql, params=()):
    return {str(k): n for k, n in conn.execute(sql, params).fetchall()}


def parse_time(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "").replace(" ", "T"))
    except ValueError:
        return None


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def not_computable(reason):
    return {"status": "NOT COMPUTABLE", "reason": reason}


def host_warning(conn, source_kind, have):
    """A hint only: hosts of raw_leaks.url vs what the owner declared."""
    if "raw_leaks" not in have:
        return None
    hosts = set()
    for (url,) in conn.execute("SELECT url FROM raw_leaks WHERE url IS NOT NULL LIMIT 500"):
        host = (urlparse(url).hostname or "").lower()
        if host:
            hosts.add(host)
    if not hosts:
        return None
    fake = all(h in ("127.0.0.1", "localhost") or h.endswith((".invalid", ".test", ".example", ".local")) for h in hosts)
    if fake and source_kind == "real":
        return "declared REAL but every raw_leaks host is loopback / reserved (mock-looking): check --source-kind"
    if not fake and source_kind in ("synthetic", "mock"):
        return f"declared {source_kind.upper()} but raw_leaks has non-reserved hosts ({sorted(hosts)[:3]}): check --source-kind"
    return None


def counts(conn, have):
    out = {}
    if "leaks" in have:
        out["leaks_total"] = conn.execute("SELECT COUNT(*) FROM leaks").fetchone()[0]
        out["leaks_by_origin"] = counter(conn, "SELECT origin, COUNT(*) FROM leaks GROUP BY 1")
        out["leaks_by_hidden_content_status"] = counter(conn, "SELECT hidden_content_status, COUNT(*) FROM leaks GROUP BY 1")
    if "leak_analysis" in have:
        out["analysis_rows_by_pass"] = counter(conn, "SELECT pass_type, COUNT(*) FROM leak_analysis GROUP BY 1")
        out["latest_analysis_by_geo"] = counter(conn, f"SELECT geo_classification, COUNT(*) FROM ({LATEST}) GROUP BY 1")
        out["latest_analysis_by_category"] = counter(conn, f"SELECT category, COUNT(*) FROM ({LATEST}) GROUP BY 1")
        out["leaks_without_any_analysis"] = conn.execute(
            "SELECT COUNT(*) FROM leaks l WHERE NOT EXISTS (SELECT 1 FROM leak_analysis a WHERE a.leak_id = l.id)").fetchone()[0] if "leaks" in have else None
    if "urgent_leaks" in have:
        out["urgent_leaks_view_rows"] = conn.execute("SELECT COUNT(*) FROM urgent_leaks").fetchone()[0]
    if "site_interactions" in have:
        out["replies_by_status"] = counter(conn, "SELECT status, COUNT(*) FROM site_interactions WHERE action_type='reply' GROUP BY 1")
    if "reply_claims" in have and "site_interactions" in have:
        out["reply_claims_without_a_recorded_result"] = conn.execute(
            "SELECT COUNT(*) FROM reply_claims c WHERE NOT EXISTS (SELECT 1 FROM site_interactions s WHERE s.site_id=c.site_id AND s.thread_id=c.thread_id)").fetchone()[0]
    if "scrape_runs" in have:
        out["scrape_runs_by_mode_status"] = counter(conn, "SELECT mode || '/' || status, COUNT(*) FROM scrape_runs GROUP BY 1")
    return out


def latency(conn, have):
    if not {"leaks", "leak_analysis"} <= have:
        return not_computable("tables leaks / leak_analysis missing")
    seconds, skipped = [], 0
    for row in conn.execute(f"SELECT l.first_seen_at AS seen, a.analyzed_at AS done FROM leaks l JOIN ({LATEST}) a ON a.leak_id = l.id"):
        t0, t1 = parse_time(row["seen"]), parse_time(row["done"])
        if t0 is None or t1 is None or t1 < t0:
            skipped += 1
            continue
        seconds.append((t1 - t0).total_seconds())
    if not seconds:
        return not_computable(f"no leak with both first_seen_at and analyzed_at parseable (skipped {skipped})")
    return {"definition": "leaks.first_seen_at -> latest leak_analysis.analyzed_at (seconds)", "n": len(seconds), "skipped": skipped,
            "p50": percentile(seconds, 0.5), "p90": percentile(seconds, 0.9), "max": max(seconds)}


def degraded(conn, have):
    out = {}
    if "leak_analysis" in have:
        total = conn.execute(f"SELECT COUNT(*) FROM ({LATEST})").fetchone()[0]
        out["text_model_used_latest"] = counter(conn, f"SELECT COALESCE(model_used,'(none)'), COUNT(*) FROM ({LATEST}) GROUP BY 1")
        if "needs_reanalysis" in columns(conn, "leak_analysis"):
            n = conn.execute(f"SELECT COUNT(*) FROM ({LATEST}) WHERE needs_reanalysis = 1").fetchone()[0]
            out["text_degraded"] = {"needs_reanalysis": n, "of": total, "share": round(n / total, 4) if total else None}
        else:
            out["text_degraded"] = not_computable("column leak_analysis.needs_reanalysis absent (database older than D-064: run tools/migrate_db.py on a copy)")
    if "leak_images" in have:
        out["images_by_status"] = counter(conn, "SELECT status, COUNT(*) FROM leak_images GROUP BY 1")
        n, total = conn.execute("SELECT COALESCE(SUM(degraded),0), COUNT(*) FROM leak_images").fetchone()
        out["images_degraded"] = {"degraded": n, "of": total, "share": round(n / total, 4) if total else None}
        if "image_review" in have:
            out["image_review_by_status"] = counter(conn, "SELECT status, COUNT(*) FROM image_review GROUP BY 1")
    if "leak_links" in have:
        out["links_by_status"] = counter(conn, "SELECT status, COUNT(*) FROM leak_links GROUP BY 1")
        out["links_by_final_verdict"] = counter(conn, "SELECT COALESCE(final_verdict,'(none)'), COUNT(*) FROM leak_links GROUP BY 1")
        out["links_needing_manual_review"] = conn.execute("SELECT COUNT(*) FROM leak_links WHERE needs_manual_review = 1").fetchone()[0]
        if "link_review" in have:
            out["link_review_by_effective_verdict"] = counter(conn, "SELECT effective_verdict, COUNT(*) FROM link_review GROUP BY 1")
    return out


def alert_volume(conn, have):
    if "alerts" not in have:
        return not_computable("table alerts missing")
    return {"by_type_severity": counter(conn, "SELECT alert_type || '/' || severity, COUNT(*) FROM alerts GROUP BY 1"),
            "by_state": counter(conn, "SELECT state, COUNT(*) FROM alerts GROUP BY 1"),
            "per_day": counter(conn, "SELECT substr(created_at,1,10), COUNT(*) FROM alerts GROUP BY 1 ORDER BY 1"),
            "palestine_alerts_by_owner_verdict": counter(conn, "SELECT state, COUNT(*) FROM alerts WHERE alert_type='palestine_leak' GROUP BY 1")}


def read_labels(path):
    labels, bad = {}, 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                leak_id, expected = int(row["leak_id"]), int(row["expected_palestine"])
            except (KeyError, ValueError, TypeError):
                bad += 1
                continue
            if expected in (0, 1):
                labels[leak_id] = expected
            else:
                bad += 1
    return labels, bad


def detection(conn, have, labels_path):
    """Precision / recall of the Palestine decision (latest analysis: geo_classification == 'palestine') against the owner's labels."""
    if not labels_path:
        return not_computable("no --labels file (labelled sample needed: CSV leak_id,expected_palestine)")
    if "leak_analysis" not in have:
        return not_computable("table leak_analysis missing")
    labels, bad = read_labels(labels_path)
    predicted = {r["leak_id"]: 1 if r["geo_classification"] == "palestine" else 0 for r in conn.execute(LATEST)}
    tp = fp = fn = tn = 0
    unanalysed = 0
    for leak_id, expected in labels.items():
        if leak_id not in predicted:
            unanalysed += 1
            continue
        got = predicted[leak_id]
        tp += got and expected
        fp += got and not expected
        fn += (not got) and expected
        tn += (not got) and not expected
    n = tp + fp + fn + tn
    if n == 0:
        return not_computable(f"none of the {len(labels)} labelled leaks has an analysis row (bad label rows: {bad})")
    out = {"n_labelled_and_analysed": n, "tp": tp, "fp": fp, "fn": fn, "tn": tn, "labelled_but_unanalysed": unanalysed, "bad_label_rows": bad,
           "precision": round(tp / (tp + fp), 4) if tp + fp else None, "recall": round(tp / (tp + fn), 4) if tp + fn else None}
    if out["precision"] and out["recall"]:
        out["f1"] = round(2 * out["precision"] * out["recall"] / (out["precision"] + out["recall"]), 4)
    if n < MIN_LABELLED:
        out["warning"] = f"only {n} labelled leaks (< {MIN_LABELLED}): too small to quote as a result"
    return out


def results_csv(path):
    groups = defaultdict(Counter)
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            groups[(row.get("item_id") or ":").split(":")[0]][row.get("pass") or "?"] += 1
    notes = {"real": "real (REAL model calls on SYNTHETIC images - not real leaks)"}   # the word "real" in results.csv is about the model, never about the data
    return {notes.get(g, g): dict(c) for g, c in sorted(groups.items())}


def summary_json(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    keep = ("generated", "git_head", "items", "pass_fail_per_group", "mismatches", "palestine_signal", "image_review_counts")
    return {k: data[k] for k in keep if k in data}


def labels_template(conn, have):
    if "leaks" not in have:
        raise SystemExit("table leaks missing")
    writer = csv.writer(sys.stdout)
    writer.writerow(["leak_id", "title", "expected_palestine"])
    for row in conn.execute("SELECT id, title FROM leaks ORDER BY id"):
        writer.writerow([row["id"], (row["title"] or "")[:120], ""])


def evaluate(db_path, source_kind, labels=None, results=None, summary=None):
    with tempfile.TemporaryDirectory(prefix="dw_eval_") as tmp:
        conn = open_copy(copy_db(db_path, tmp))
        try:
            have = tables(conn)
            report = {"source_kind": source_kind, "database": str(db_path), "host_warning": host_warning(conn, source_kind, have),
                      "counts": counts(conn, have), "latency": latency(conn, have), "degraded": degraded(conn, have),
                      "alerts": alert_volume(conn, have), "detection": detection(conn, have, labels)}
        finally:
            conn.close()
    if results:
        report["synthetic_results_csv"] = results_csv(results)
    if summary:
        report["synthetic_summary_json"] = summary_json(summary)
    return report


def banner(kind):
    text = {"synthetic": "SYNTHETIC DATA - plumbing / invented samples. NOT a measure of quality on real leaks.",
            "mock": "MOCK FORUM DATA - generated by tests/mock_forum. NOT real.",
            "real": "REAL DATA - from the live site (pilot / backfill)."}[kind]
    return "=" * 100 + f"\n DATA KIND: {kind.upper()} | {text}\n" + "=" * 100


def render(report):
    lines = [banner(report["source_kind"]), f"database (copied, read-only): {report['database']}"]
    if report["host_warning"]:
        lines.append("WARNING: " + report["host_warning"])
    for title in ("counts", "latency", "degraded", "alerts", "detection", "synthetic_results_csv", "synthetic_summary_json"):
        if title in report:
            lines += ["", f"--- {title} ---", json.dumps(report[title], indent=1, ensure_ascii=False, sort_keys=True)]
    if report["source_kind"] != "real":
        lines += ["", "NOTE: every figure above is from non-real data; it cannot be quoted as a result on real leaks."]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True, help="DB file: it is COPIED, never opened in place")
    ap.add_argument("--source-kind", required=True, choices=SOURCE_KINDS)
    ap.add_argument("--labels", help="CSV leak_id,expected_palestine (0/1) filled by the owner")
    ap.add_argument("--results-csv", help="results.csv of an evidence bundle (synthetic)")
    ap.add_argument("--summary-json", help="summary.json of an evidence bundle (synthetic)")
    ap.add_argument("--labels-template", action="store_true", help="print a labels CSV to fill, then exit")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.labels_template:
        with tempfile.TemporaryDirectory(prefix="dw_eval_") as tmp:
            conn = open_copy(copy_db(args.db, tmp))
            labels_template(conn, tables(conn))
            conn.close()
        return 0
    report = evaluate(args.db, args.source_kind, args.labels, args.results_csv, args.summary_json)
    print(json.dumps(report, indent=1, ensure_ascii=False, sort_keys=True) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
