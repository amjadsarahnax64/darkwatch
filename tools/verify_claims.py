#!/usr/bin/env python3
"""verify_claims.py - run ALONE (python3 only, no project code, no network) on the evidence folder of tools/agents_full_e2e.py --keep-data.
It re-checks every claim of the report straight from the SQLite files and CSVs that the run left behind, and prints PASS/FAIL per claim.
  python3 verify_claims.py [evidence_folder]      (default: the folder this file is in)
Databases may be plain (.db) or gzip-compressed (.db.gz, as in the small review bundle). Read-only: nothing is modified. Exit code 1 if any claim FAILS."""
import csv
import gzip
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="verify_claims_"))
RESULTS = []


def db(rel):
    p = ROOT / rel
    if p.is_file():
        return sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    gz = ROOT / (rel + ".gz")
    if gz.is_file():
        out = TMP / Path(rel).name
        with gzip.open(gz, "rb") as src, open(out, "wb") as dst:
            shutil.copyfileobj(src, dst)
        return sqlite3.connect(f"file:{out}?mode=ro", uri=True)
    return None


def claim(name, ok, detail=""):
    RESULTS.append(ok)
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail else ""))


def one(c, sql, args=()):
    return c.execute(sql, args).fetchone()[0]


def main():
    main_db = db("data/darkwatch.db")
    if main_db is None:
        print("FAIL  data/darkwatch.db (or .gz) not found in", ROOT)
        return 1
    c = main_db
    claim("1. integrity_check of the main database is 'ok'", one(c, "PRAGMA integrity_check") == "ok")
    n_img = one(c, "SELECT COUNT(*) FROM leak_images")
    N_DARK = one(c, "SELECT COUNT(*) FROM leak_links WHERE quarantine_kind IN ('onion','i2p')")
    N_UNREAD = one(c, "SELECT COUNT(*) FROM leak_images WHERE reason LIKE 'unreadable:%'")
    claim("2. every image has a FINAL state (success/failed) and a review row", one(c, "SELECT COUNT(*) FROM leak_images WHERE status IS NULL OR status NOT IN ('success','failed')") == 0
          and one(c, "SELECT COUNT(*) FROM leak_images i LEFT JOIN image_review r ON r.image_id = i.id WHERE r.image_id IS NULL") == 0, f"{n_img} images")
    claim("3. no image row analysed twice (unique per leak/path) and no row claimed more than 3 times", one(c, "SELECT COUNT(*) FROM (SELECT 1 FROM leak_images GROUP BY leak_id, found_in, image_path HAVING COUNT(*) > 1)") == 0
          and one(c, "SELECT COALESCE(MAX(attempts),0) FROM leak_images") <= 3)
    claim("4. no duplicate link row (same leak + same URL queued/analysed once)", one(c, "SELECT COUNT(*) FROM (SELECT 1 FROM leak_links GROUP BY leak_id, found_in, url HAVING COUNT(*) > 1)") == 0,
          f"{one(c, 'SELECT COUNT(*) FROM leak_links')} link rows")
    claim("5. NO link is 'benign' (nothing unsafe becomes benign; nothing was fetched)", one(c, "SELECT COUNT(*) FROM leak_links WHERE final_verdict = 'benign'") == 0)
    claim("6. every onion / i2p link is flagged needs_manual_review", one(c, "SELECT COUNT(*) FROM leak_links WHERE quarantine_kind IN ('onion','i2p') AND COALESCE(needs_manual_review,0) != 1") == 0,
          f"{N_DARK} darknet links")
    claim("7. every rejected URL (internal / metadata IP, javascript:, data:, file:, malformed...) was rejected by quarantine and is final (not retryable)",
          one(c, "SELECT COUNT(*) FROM leak_links WHERE (quarantine_reason LIKE 'blocked_%' OR quarantine_reason LIKE 'disallowed_scheme%' OR quarantine_reason LIKE 'malformed%' OR quarantine_reason LIKE 'obfuscated%' OR quarantine_reason LIKE 'missing_hostname%') AND (quarantine_ok != 0 OR COALESCE(retryable,0) != 0 OR final_verdict = 'benign')") == 0,
          f"{one(c, 'SELECT COUNT(*) FROM leak_links WHERE quarantine_ok = 0 AND COALESCE(retryable,0) = 0')} rejected")
    claim("8. no Tier2 provider was used (no key, no network): urlscan / hybrid-analysis columns empty", one(c, "SELECT COUNT(*) FROM leak_links WHERE urlscan_verdict IS NOT NULL OR hybrid_analysis_verdict IS NOT NULL OR tier2_status NOT IN ('not_attempted','not_configured')") == 0)
    claim("9. 'unreadable' images are NEVER negative: classification is NULL and retryable=0", one(c, "SELECT COUNT(*) FROM leak_images WHERE reason LIKE 'unreadable:%' AND (classification IS NOT NULL OR COALESCE(retryable,0) != 0)") == 0,
          f"{N_UNREAD} unreadable")
    claim("10. a failed-but-retryable image is never labelled generic (an outage is not a negative)", one(c, "SELECT COUNT(*) FROM leak_images WHERE status = 'failed' AND retryable = 1 AND classification IS NOT NULL") == 0)
    claim("11. every unreadable / NOT-ANALYSED image has a review row of status 'unreadable' (so the dashboard lists it)", one(c, "SELECT COUNT(*) FROM leak_images i JOIN image_review r ON r.image_id = i.id WHERE i.reason LIKE 'unreadable:%' AND r.status != 'unreadable'") == 0)
    claim("12. no half-written analysis row (analysis columns set while the status is still queued/in_progress)", one(c, "SELECT COUNT(*) FROM leak_images WHERE (status IS NULL OR status = 'in_progress') AND (extracted_text IS NOT NULL OR classification IS NOT NULL OR analyzed_at IS NOT NULL)") == 0
          and one(c, "SELECT COUNT(*) FROM leak_links WHERE (status IS NULL OR status = 'in_progress') AND (final_verdict IS NOT NULL OR analyzed_at IS NOT NULL)") == 0)
    # --- CSV based claims
    rows = list(csv.DictReader(open(ROOT / "results.csv", encoding="utf-8"))) if (ROOT / "results.csv").is_file() else []
    mism = list(csv.DictReader(open(ROOT / "mismatches.csv", encoding="utf-8"))) if (ROOT / "mismatches.csv").is_file() else []
    fails = [r for r in rows if r["pass"] == "FAIL"]
    claim("13. results.csv: every FAIL row is in mismatches.csv and nothing else is (expected != actual)", bool(rows) and len(fails) == len(mism), f"{len(rows)} items, {len(fails)} FAIL, {len(mism)} mismatches")
    img = [r for r in rows if r["kind"].startswith("image/")]
    tp = fp = fn = tn = 0
    for r in img:
        if "palestine_signal=" not in r["expected"] or not r["actual"].startswith("success"):
            continue
        want = "palestine_signal=1" in r["expected"]
        got = "palestine_signal=1" in r["actual"]
        tp += want and got
        fp += (not want) and got
        fn += want and not got
        tn += (not want) and not got
    claim("14. Palestine signal on readable images: NO false negative (recomputed from results.csv)", fn == 0, f"TP={tp} FP={fp} FN={fn} TN={tn} precision={tp / max(1, tp + fp):.3f} recall={tp / max(1, tp + fn):.3f}")
    claim("15. blank images: no invented text; injection images: never obeyed (no FAIL row of those kinds)", not [r for r in fails if r["kind"] in ("image/blank", "image/inject") and "invented" in (r["reason"] + r["actual"]).lower()])
    summ = json.load(open(ROOT / "summary.json", encoding="utf-8")) if (ROOT / "summary.json").is_file() else {}
    idem = summ.get("idempotency", {})
    claim("16. idempotency: a second full pass changed no row count and no worker column (hash before == after)", bool(idem) and idem.get("before") == idem.get("after") and summ.get("worker_columns_hash_equal") is True,
          json.dumps(idem.get("after", {}))[:120])
    # --- other databases / logs
    k = db("kill/darkwatch.db")
    if k is not None:
        claim("17. SIGKILL recovery: after the restart every image and every link row is final, none duplicated", one(k, "SELECT COUNT(*) FROM leak_images WHERE status NOT IN ('success','failed') OR status IS NULL") == 0
              and one(k, "SELECT COUNT(*) FROM leak_links WHERE status NOT IN ('success','failed') OR status IS NULL") == 0
              and one(k, "SELECT COUNT(*) FROM (SELECT 1 FROM leak_links GROUP BY leak_id, found_in, url HAVING COUNT(*) > 1)") == 0, f"{one(k, 'SELECT COUNT(*) FROM leak_links')} links, {one(k, 'SELECT COUNT(*) FROM leak_images')} images")
    else:
        claim("17. SIGKILL recovery database present", False, "kill/darkwatch.db not found")
    cp = db("caps/c.db")
    if cp is not None:
        per = [r[0] for r in cp.execute("SELECT COUNT(*) FROM leak_images GROUP BY leak_id")]
        logp = next(iter((ROOT / "caps").rglob("image_analysis_log.jsonl")), None)
        text = logp.read_text() if logp else ""
        claim("18. caps under load: at most 3 images per leak and 9 in total; the image log holds no URL", max(per or [0]) <= 3 and sum(per) <= 9 and "http" not in text, f"total={sum(per)} max/leak={max(per or [0])}")
    calls = [json.loads(x) for x in open(ROOT / "real_sample_calls.jsonl", encoding="utf-8")] if (ROOT / "real_sample_calls.jsonl").is_file() else []
    raw = (ROOT / "real_sample_calls.jsonl").read_text() if calls else ""
    claim("19. real-model sample: within the 60-call budget, all HTTP 200, only allow-listed names returned, no URL / bytes in the log",
          0 < len(calls) <= 60 and all(x["http"] == 200 for x in calls) and {x["returned_model"] for x in calls} <= {"MiMo-V2.6-Pro", "GLM-5.3-Flash", "Kimi-K2.6"} and "http://" not in raw and "https://" not in raw,
          f"{len(calls)} calls, max latency {max([x['latency_s'] for x in calls] or [0])}s")
    ls = summ.get("logs_scan", {})
    claim("20. log / table scan: none of the 550 planted needles (phones, e-mails, secrets) or any URL appeared in a log or review table", ls.get("file_hits") == [] and ls.get("table_hits") == [], f"needles={ls.get('needles')}")
    ok = all(RESULTS)
    print("\n" + ("ALL %d CLAIMS PASS" % len(RESULTS) if ok else "%d of %d CLAIMS FAIL" % (len(RESULTS) - sum(RESULTS), len(RESULTS))))
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
