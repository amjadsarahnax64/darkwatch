#!/usr/bin/env python3
"""Make the SMALL committed evidence bundle of tools/pilot_workflow_e2e.py (+ the real text-chain run of tools/text_chain_e2e.py): summary.json, results.csv, mismatches.csv,
report.json, raw real-call logs (no text/URLs/bytes), provider log, DBs gzip-compressed, verify_workflow_claims.py, README.md (Arabic). Scans for secret-like names/content first.
  python3 tools/bundle_workflow_evidence.py BIG_EVIDENCE_DIR TEXT_CHAIN_DIR OUT_DIR"""
import csv
import gzip
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SECRET_NAMES = re.compile(r"(^\.env|\.gate_key|\.flag$|\.pem$|\.key$|id_rsa|token|secret|credential)", re.I)
SECRET_CONTENT = re.compile(r"(BEGIN [A-Z ]*PRIVATE KEY|api[_-]?key\s*[:=]\s*\S{8,}|bearer\s+[A-Za-z0-9._-]{20,}|sk-[A-Za-z0-9]{20,}|discord(app)?\.com/api/webhooks|password\s*[:=]\s*\S+)", re.I)


def main():
    big, tc, out = (Path(x).expanduser().resolve() for x in sys.argv[1:4])
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    for n in ("results.csv", "mismatches.csv", "report.json", "real_image_vision_calls.jsonl", "real_image_text_calls.jsonl", "tier2_provider_log.jsonl", "discord_dryrun.txt"):
        if (big / n).is_file():
            shutil.copy(big / n, out / n)
    for n in ("text_chain_real_report.json", "text_chain_real_calls.jsonl"):
        shutil.copy(tc / n, out / n)
    for part in ("image", "link", "rehearsal"):
        (out / part).mkdir()
        with open(big / part / "darkwatch.db", "rb") as a, gzip.open(out / part / "darkwatch.db.gz", "wb", compresslevel=9) as b:
            shutil.copyfileobj(a, b)
    shutil.copy(HERE / "verify_workflow_claims.py", out / "verify_workflow_claims.py")
    rep = json.load(open(out / "report.json", encoding="utf-8"))
    res = list(csv.DictReader(open(out / "results.csv", encoding="utf-8")))
    with open(out / "mismatches.csv", "w", newline="", encoding="utf-8") as fh:             # expected != actual: FAIL and DEVIATION(explained)
        w = csv.DictWriter(fh, fieldnames=list(res[0].keys()))
        w.writeheader()
        w.writerows([r for r in res if r["pass"] != "PASS"])
    tcr = json.load(open(out / "text_chain_real_report.json", encoding="utf-8"))
    by = {}
    for r in res:
        by.setdefault(r["part"], {}).setdefault(r["pass"], 0)
        by[r["part"]][r["pass"]] += 1
    tcalls = [json.loads(x) for x in open(out / "text_chain_real_calls.jsonl")]
    summary = {"verdict": rep["verdict"], "checks": rep["checks"], "items_by_part": by, "seconds": rep.get("seconds"), "proxies_checked": rep.get("proxies"),
               "text_chain_real": {"models_listed_by_8080": tcr["models_listed_by_8080"], "chain": tcr["chain"], "calls": len(tcalls), "labels": tcr["labels"], "pending_leaks": tcr["pending_leaks"],
                                   "degraded": tcr["degraded"], "outcomes": {o: sum(1 for c in tcalls if c["outcome"] == o) for o in {c["outcome"] for c in tcalls}},
                                   "answered_by": sorted({c["returned"] for c in tcalls if c.get("returned")}), "max_latency_s": max(c["latency_s"] for c in tcalls)},
               "real_image": {"vision_calls": len([x for x in open(out / "real_image_vision_calls.jsonl")]) if (out / "real_image_vision_calls.jsonl").is_file() else None,
                              "text_calls": len([x for x in open(out / "real_image_text_calls.jsonl")]) if (out / "real_image_text_calls.jsonl").is_file() else None},
               "link_kill": rep.get("link_kill"), "rehearsal_rounds": rep.get("rehearsal_rounds")}
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    shutil.copy(HERE / "workflow_evidence_README_ar.md", out / "README.md")
    scan = {"secret_like_names": [], "secret_content_hits": []}
    for p in sorted(out.rglob("*")):
        if p.is_file() and SECRET_NAMES.search(p.name):
            scan["secret_like_names"].append(p.name)
            p.unlink()
        elif p.is_file() and p.suffix in (".json", ".jsonl", ".csv", ".md", ".txt", ".py"):
            for m in SECRET_CONTENT.finditer(p.read_text(errors="ignore")):
                if p.name not in ("bundle_workflow_evidence.py",) and "SECRET_CONTENT" not in m.group(0):
                    scan["secret_content_hits"].append((p.name, m.group(0)[:30]))
    (out / "scan_report.json").write_text(json.dumps(scan, indent=1), encoding="utf-8")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(json.dumps({"out": str(out), "bytes": size, "scan": scan}, indent=1))


if __name__ == "__main__":
    main()
