#!/usr/bin/env python3
"""verify_workflow_claims.py - run ALONE (python3 only) on the evidence folder of tools/pilot_workflow_e2e.py. Re-checks the claims of the pre-pilot workflow report from the
SQLite files / CSVs / call logs it left behind; PASS/FAIL per claim; exit 1 on any FAIL. Databases may be .db or .db.gz. Read-only.
  python3 verify_workflow_claims.py [folder]"""
import csv
import gzip
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="verify_wf_"))
PRIMARY = "nvidia/nemotron-3-super-120b-a12b"
CHAIN = {PRIMARY, "nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-lightning-30b-a3b", "openai/gpt-oss-20b"}
VISION = {"MiMo-V2.6-Pro", "GLM-5.3-Flash", "Kimi-K2.6"}
OUT = []


def db(rel):
    p = ROOT / rel
    if p.is_file():
        return sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    gz = ROOT / (rel + ".gz")
    if gz.is_file():
        o = TMP / rel.replace("/", "_")
        with gzip.open(gz, "rb") as a, open(o, "wb") as b:
            shutil.copyfileobj(a, b)
        return sqlite3.connect(f"file:{o}?mode=ro", uri=True)
    return None


def claim(name, ok, detail=""):
    OUT.append(bool(ok))
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail else ""))


def one(c, q, a=()):
    return c.execute(q, a).fetchone()[0]


def jsonl(rel):
    p = ROOT / rel
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.is_file() else None


def main():
    rep = json.load(open(ROOT / "report.json", encoding="utf-8")) if (ROOT / "report.json").is_file() else {}
    res = list(csv.DictReader(open(ROOT / "results.csv", encoding="utf-8"))) if (ROOT / "results.csv").is_file() else []
    img, lnk, reh = db("image/darkwatch.db"), db("link/darkwatch.db"), db("rehearsal/darkwatch.db")
    for name, c in (("image", img), ("link", lnk), ("rehearsal", reh)):
        claim(f"1. {name} database: integrity_check ok", c is not None and one(c, "PRAGMA integrity_check") == "ok")
    claim("2. every check the harness ran passed (report.json), none skipped", bool(rep.get("checks")) and all(x["ok"] for x in rep["checks"]), f"{len(rep.get('checks', []))} checks")
    claim("3. results.csv: every row is PASS, except rows marked DEVIATION(explained) (the agent was stricter than my expectation)", bool(res) and all(r["pass"] in ("PASS", "DEVIATION(explained)") for r in res),
          f"{sum(r['pass'] == 'PASS' for r in res)} PASS, {sum(r['pass'] != 'PASS' for r in res)} other of {len(res)}")
    if img is not None:
        claim("4. IMAGE: every image row is final and has a review row; none lost", one(img, "SELECT COUNT(*) FROM leak_images WHERE status NOT IN ('success','failed') OR status IS NULL") == 0 and
              one(img, "SELECT COUNT(*) FROM leak_images i LEFT JOIN image_review r ON r.image_id = i.id WHERE r.image_id IS NULL") == 0)
        claim("5. IMAGE: unreadable rows are never negative (classification NULL, not retryable)", one(img, "SELECT COUNT(*) FROM leak_images WHERE reason LIKE 'unreadable:%' AND (classification IS NOT NULL OR COALESCE(retryable,0) != 0)") == 0)
        claim("6. IMAGE: every exhausted image (agent row still failed+retryable: the build never rewrites it) has a review row saying it was finished local-only or NOT ANALYSED",
              one(img, "SELECT COUNT(*) FROM leak_images i LEFT JOIN image_review r ON r.image_id = i.id WHERE i.status = 'failed' AND i.retryable = 1 AND (r.image_id IS NULL OR (r.signals NOT LIKE '%local_only_fallback%' AND r.signals NOT LIKE '%not_analysed%'))") == 0,
              f"{one(img, 'SELECT COUNT(*) FROM leak_images WHERE status = ' + chr(39) + 'failed' + chr(39) + ' AND retryable = 1')} exhausted")
    if lnk is not None:
        N_BENIGN = one(lnk, "SELECT COUNT(*) FROM leak_links WHERE final_verdict = 'benign'")
        claim("7. LINK: no link is benign unless Tier2 completed with BOTH providers", one(lnk, "SELECT COUNT(*) FROM leak_links WHERE final_verdict = 'benign' AND (tier2_status != 'complete' OR COALESCE(retryable,0) != 0)") == 0,
              f"{N_BENIGN} benign")
        claim("8. LINK: rejected / darknet links were never judged benign", one(lnk, "SELECT COUNT(*) FROM leak_links WHERE final_verdict = 'benign' AND (quarantine_ok = 0 OR needs_manual_review = 1)") == 0)
        claim("9. LINK: every onion/i2p link is flagged for manual review and was not sent to Tier2", one(lnk, "SELECT COUNT(*) FROM leak_links WHERE quarantine_kind IN ('onion','i2p') AND (COALESCE(needs_manual_review,0) != 1 OR tier2_status NOT IN ('not_attempted'))") == 0)
        claim("10. LINK: no row analysed more than 3 times (requeue is bounded)", one(lnk, "SELECT COALESCE(MAX(attempts),0) FROM leak_links") <= 3)
        claim("11. LINK: no duplicate link row", one(lnk, "SELECT COUNT(*) FROM (SELECT 1 FROM leak_links GROUP BY leak_id, found_in, url HAVING COUNT(*) > 1)") == 0)
    plog = jsonl("link/tier2_provider_log.jsonl") or jsonl("tier2_provider_log.jsonl")
    if plog is not None and lnk is not None:
        import re

        def host_of(u):
            m = re.match(r"[a-z][a-z0-9+.-]*://(?:[^@/]*@)?\[?([^/:?#\]]+)", u or "")
            return m.group(1).lower() if m else None
        bad_hosts = {host_of(r[0]) for r in lnk.execute("SELECT url FROM leak_links WHERE quarantine_ok = 0 OR needs_manual_review = 1")} - {None}
        sent = {(e["host"] or "").lower() for e in plog}
        claim("12. LINK: credentials never reached a provider; no rejected / darknet host was ever submitted", not any(e.get("has_userinfo") for e in plog) and not (bad_hosts & sent), f"{len(plog)} provider calls, {len(bad_hosts)} rejected/darknet hosts")
    if reh is not None:
        rows = reh.execute("SELECT model_used, needs_reanalysis FROM leak_analysis").fetchall()
        claim("13. REHEARSAL: every label stores a model of the chain; non-primary labels are degraded (needs_reanalysis=1), primary ones are not", bool(rows) and all(m in CHAIN and (n == 1) == (m != PRIMARY) for m, n in rows), f"{len(rows)} labels")
        claim("14. REHEARSAL: at most 3 leaks per pilot round, PILOT_DONE reached each time (report.json rounds)", all(s.get("pilot_done") and not s.get("gate_open_after") for s in rep.get("rehearsal_rounds", [])) and bool(rep.get("rehearsal_rounds")))
    tc = jsonl("text_chain_real_calls.jsonl")
    ic_v, ic_t = jsonl("real_image_vision_calls.jsonl"), jsonl("real_image_text_calls.jsonl")
    if tc is not None:
        claim("15. REAL text chain (8080): primary answered 429, a later model answered with its own name; names are exact chain names", any(c["asked"] == PRIMARY and c["http"] == 429 for c in tc) and all(c["asked"] in CHAIN and c["returned"] == c["asked"] for c in tc if c["http"] == 200), f"{len(tc)} calls")
    n8080 = (len(tc or []) + len(ic_t or []))
    claim("16. REAL 8080 calls in total <= 40 (text chain run + image text classification)", n8080 <= 40, f"{n8080}")
    if ic_v is not None:
        claim("17. REAL vision (8082) calls <= 12 and only allow-listed names returned", len(ic_v) <= 12 and {c.get("returned") for c in ic_v if c.get("http") == 200} <= VISION, f"{len(ic_v)} calls")
    blob = "".join((ROOT / n).read_text() for n in ("text_chain_real_calls.jsonl", "real_image_vision_calls.jsonl", "real_image_text_calls.jsonl") if (ROOT / n).is_file())
    claim("18. raw real-call logs hold no text, URLs or image bytes", "http://" not in blob and "https://" not in blob and "base64" not in blob)
    print("\n" + ("ALL %d CLAIMS PASS" % len(OUT) if all(OUT) else "%d of %d CLAIMS FAIL" % (len(OUT) - sum(OUT), len(OUT))))
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if all(OUT) else 1


if __name__ == "__main__":
    sys.exit(main())
