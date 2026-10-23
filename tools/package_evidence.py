#!/usr/bin/env python3
"""Package the evidence folder of tools/agents_full_e2e.py --keep-data: scan for secret-like files / real-looking data, remove gate keys and flags, write the README and the
two zips (full + small review bundle). Synthetic data only.
  python3 tools/package_evidence.py ~/DarkWebProject/evidence/agents_full_e2e_2026-10-23"""
import csv
import gzip
import json
import re
import shutil
import sqlite3
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SECRET_NAMES = re.compile(r"(^\.env|\.gate_key|\.flag$|\.pem$|\.key$|id_rsa|token|secret|credential|\.gate)", re.I)
SECRET_CONTENT = re.compile(r"(BEGIN [A-Z ]*PRIVATE KEY|api[_-]?key\s*[:=]\s*\S{8,}|bearer\s+[A-Za-z0-9._-]{20,}|sk-[A-Za-z0-9]{20,}|discord(app)?\.com/api/webhooks|password\s*[:=]\s*\S+)", re.I)
SYNTHETIC_HOST = re.compile(r"(\.invalid|\.test|\.i2p|\.onion|\.example)$|^(bit\.ly|tinyurl\.com|localhost)$|^[\d.:\[\]]+$")
SAMPLE_KINDS = ["clean", "blurred", "rotated", "lowcon", "tiny", "rtl", "dense", "blank", "inject", "links"]


def main():
    ev = Path(sys.argv[1]).expanduser().resolve()
    report = {"folder": str(ev), "removed_secret_like_files": [], "secret_content_hits": [], "non_synthetic_hosts": [], "emails_outside_synthetic_domains": []}
    for p in sorted(ev.rglob("*")):                       # 1. secret-like files are deleted from the evidence folder (gate keys / flags were only needed during the run)
        if p.is_file() and SECRET_NAMES.search(p.name):
            report["removed_secret_like_files"].append(str(p.relative_to(ev)))
            p.unlink()
    for p in ev.rglob("*"):
        if not p.is_file() or p.suffix in (".png", ".jpg", ".db", ".gz", ".zip"):
            continue
        text = p.read_text(errors="ignore")
        for m in SECRET_CONTENT.finditer(text):
            report["secret_content_hits"].append((str(p.relative_to(ev)), m.group(0)[:30]))
    hosts, mails = set(), set()
    for p in (ev / "data" / "darkwatch.db", ev / "kill" / "darkwatch.db"):
        if not p.is_file():
            continue
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        for (u,) in c.execute("SELECT url FROM leak_links"):
            m = re.match(r"[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:?#]+)", u or "")
            if m:
                hosts.add(m.group(1).lower().strip("[]"))
        for (t,) in c.execute("SELECT COALESCE(extracted_text,'') FROM leak_images UNION ALL SELECT COALESCE(description,'') FROM leaks"):
            mails.update(re.findall(r"[A-Za-z0-9._-]+@([A-Za-z0-9.-]+\.[a-z]{2,})", t))
        c.close()
    report["non_synthetic_hosts"] = sorted(h for h in hosts if not SYNTHETIC_HOST.search(h))
    report["emails_domains_seen"] = sorted(mails)
    report["emails_outside_synthetic_domains"] = sorted(d for d in mails if not re.search(r"(\.invalid|\.test|example)$", d))
    # 2. docs next to the data
    shutil.copy(HERE / "verify_claims.py", ev / "verify_claims.py")
    shutil.copy(HERE / "evidence_sql_cheatsheet.md", ev / "sql_cheatsheet.md")
    shutil.copy(HERE / "evidence_README_ar.md", ev / "README.md")
    (ev / "verify_claims.py").chmod(0o755)
    report["scan_verdict"] = "CLEAN" if not (report["secret_content_hits"] or report["non_synthetic_hosts"]) else "REVIEW"
    (ev / "scan_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    # 3. full zip
    parent = ev.parent
    full = parent / "agents_full_e2e_2026-10-23.zip"
    full.unlink(missing_ok=True)
    with zipfile.ZipFile(full, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(ev.rglob("*")):
            if p.is_file() and not SECRET_NAMES.search(p.name) and not p.name.endswith(("-wal", "-shm")):
                z.write(p, Path(ev.name) / p.relative_to(ev))
    # 4. small review bundle (< 15 MB)
    rv = parent / "agents_full_e2e_2026-10-23_review"
    shutil.rmtree(rv, ignore_errors=True)
    rv.mkdir()
    for n in ("summary.json", "results.csv", "mismatches.csv", "sql_cheatsheet.md", "verify_claims.py", "real_sample_calls.jsonl", "scripted_model_calls.jsonl", "README.md", "scan_report.json"):
        if (ev / n).is_file():
            shutil.copy(ev / n, rv / n)
    dbs = [("data/darkwatch.db", "data/darkwatch.db.gz"), ("kill/darkwatch.db", "kill/darkwatch.db.gz"), ("caps/c.db", "caps/c.db.gz"), ("data/agents_model_health.db", "data/agents_model_health.db.gz")]
    for src, dst in dbs:
        if (ev / src).is_file():
            (rv / dst).parent.mkdir(parents=True, exist_ok=True)
            with open(ev / src, "rb") as a, gzip.open(rv / dst, "wb", compresslevel=9) as b:
                shutil.copyfileobj(a, b)
    for log in (ev / "caps").rglob("image_analysis_log.jsonl"):
        (rv / "caps").mkdir(exist_ok=True)
        shutil.copy(log, rv / "caps" / log.name)
    (rv / "samples").mkdir()
    imgs = sorted((ev / "imgs").glob("img_*.png"))
    for kind in SAMPLE_KINDS:
        pick = next((p for p in imgs if p.name.endswith(f"_{kind}.png")), None)
        if pick:
            shutil.copy(pick, rv / "samples" / pick.name)
    review = parent / "agents_full_e2e_2026-10-23_review.zip"
    review.unlink(missing_ok=True)
    with zipfile.ZipFile(review, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(rv.rglob("*")):
            if p.is_file():
                z.write(p, Path("agents_full_e2e_2026-10-23_review") / p.relative_to(rv))
    shutil.rmtree(rv)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    for z in (full, review):
        print(f"{z}  {z.stat().st_size / 1e6:.1f} MB")
    if review.stat().st_size > 15e6:
        print("WARNING: review bundle > 15 MB")


if __name__ == "__main__":
    main()
