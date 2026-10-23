#!/usr/bin/env python3
"""Builds REAL_CALLS.csv + REAL_CALLS_TOTALS.md ONLY from files that exist on disk (raw call logs, JSON reports, and the session transcript file). Nothing from memory.
Local timestamps in the logs are UTC+03:00 (the machine's zone: file mtimes show +0300); they are converted to UTC here. Run from build_claude/."""
import csv
import json
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

HOME = Path("/home/Tesla/DarkWebProject")
OUT = Path(__file__).resolve().parent
ROWS = []
TRANSCRIPT = next((HOME.parent / ".claude/projects/-home-Tesla-DarkWebProject-build-claude").glob("1dcb6567*.jsonl"), None)


def utc(local_ts):
    return (datetime.strptime(local_ts, "%Y-%m-%dT%H:%M:%S") - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")


def mtime_utc(p):
    return datetime.fromtimestamp(Path(p).stat().st_mtime, __import__('datetime').timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def add(ts, port, purpose, asked, returned, http, latency, source, line, backed, count=1, note=""):
    ROWS.append({"utc_timestamp": ts, "port": port, "purpose": purpose, "requested_model": asked, "returned_model": returned, "http_status": http, "latency_s": latency,
                 "tokens": "NOT LOGGED", "source_file": source, "source_line": line, "backed_by": backed, "count": count, "note": note})


# 1. vision probe (8082): raw rows, no per-call timestamp
p = HOME / "supervisor/vision_probe/run2_synthetic.jsonl"
for i, l in enumerate(p.read_text().splitlines(), 1):
    r = json.loads(l)
    add("NOT LOGGED (file mtime %s)" % mtime_utc(p), 8082, "probe", r["model"], r["returned"], r["http"], r["seconds"], "supervisor/vision_probe/run2_synthetic.jsonl", i, "FILE")
# 2. first full e2e run: the relay-path bug (HTTP 404 from 8082), aggregated per item inside the report
p = HOME / "supervisor/agents_full_e2e_run.json"
rep = json.loads(p.read_text())["real"]
for it in rep["items"]:
    if it.get("calls"):
        add("NOT LOGGED (file mtime %s)" % mtime_utc(p), 8082, "e2e sample (FAILED: my relay forwarded the wrong path, 404)", "chain MiMo-V2.6-Pro>GLM-5.3-Flash>Kimi-K2.6", "none", "404 per the item reason text; per-call NOT LOGGED", "NOT LOGGED",
            "supervisor/agents_full_e2e_run.json (real.items[kind=%s])" % it["kind"], "-", "FILE (aggregate only)", it["calls"], "relay counted %d calls in total" % rep["calls_used"])
# 3. same task, corrected relay: 20 images, one call each (status success), no per-call log kept
p = HOME / "supervisor/agents_full_e2e_real_sample.json"
rep = json.loads(p.read_text())["real"]
for it in rep["items"]:
    add("NOT LOGGED (file mtime %s)" % mtime_utc(p), 8082, "e2e sample", "MiMo-V2.6-Pro (first of the chain)", it.get("model"), "not logged (item status=%s)" % it["status"], "NOT LOGGED",
        "supervisor/agents_full_e2e_real_sample.json (real.items[id=%s])" % it["id"], "-", "FILE (aggregate only)", it["calls"])
# 4. evidence run of the same tool (raw relay log)
p = HOME / "evidence/agents_full_e2e_2026-10-23/real_sample_calls.jsonl"
for i, l in enumerate(p.read_text().splitlines(), 1):
    r = json.loads(l)
    add(utc(r["ts"]), 8082, "e2e sample (evidence run)", r["asked_model"], r["returned_model"], r["http"], r["latency_s"], "evidence/agents_full_e2e_2026-10-23/real_sample_calls.jsonl", i, "FILE", 1, "outcome=" + r["outcome"])
# 5. pre-pilot workflow evidence run (second run; raw relay logs)
base = HOME / "build_claude/evidence/pilot_workflow_2026-10-23"
for name, port, purpose in (("text_chain_real_calls.jsonl", 8080, "chain test (tools/text_chain_e2e.py)"), ("real_image_text_calls.jsonl", 8080, "e2e sample (image agent text classification)"),
                            ("real_image_vision_calls.jsonl", 8082, "e2e sample (image agent vision)")):
    for i, l in enumerate((base / name).read_text().splitlines(), 1):
        r = json.loads(l)
        add(utc(r["ts"]), port, purpose, r["asked"], r.get("returned"), r["http"], r["latency_s"], "build_claude/evidence/pilot_workflow_2026-10-23/" + name, i, "FILE", 1, r.get("outcome", ""))
# 6. FIRST pilot-workflow run (its folder was deleted when I re-ran): the 10 relay rows survive only in the session transcript (tool output, no timestamps)
if TRANSCRIPT:
    with open(TRANSCRIPT, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if n == 14258:
                o = json.loads(line)
                txt = json.dumps(o, ensure_ascii=False)
                import re
                seen = set()
                for m in re.finditer(r"(text_|visio) (\d) (\S+) (\S+) (\d+) ([\d.]+)", txt.replace("\\n", "\n")):
                    kind, k, asked, ret, http, lat = m.groups()
                    if (kind, k) in seen:                      # the tool result appears twice in the transcript line (content + toolUseResult)
                        continue
                    seen.add((kind, k))
                    add("NOT LOGGED (run 2026-10-23, ~04:2x local)", 8080 if kind == "text_" else 8082, "e2e sample (FIRST pilot-workflow run, folder deleted)", asked, None if ret == "None" else ret, int(http), float(lat),
                        "session transcript " + TRANSCRIPT.name, n, "TRANSCRIPT (tool output)")
# 7. calls that are NOT per-call backed: aggregates (counts come from the cited files/reports; every one is flagged)
AGG = [
    (8082, "refusal test", "MiMo-V2.6-Pro", 2, "http 0 (timeouts after 120 s) x2", "session transcript lines ~11344-11350 (the jsonl it wrote, /tmp/vision_refusal.jsonl, no longer exists)", "TRANSCRIPT/NOT BACKED BY A FILE for per-call"),
    (8082, "e2e sample (tools/image_agent_e2e3.py --part real, 3 models x 12 images)", "MiMo-V2.6-Pro/GLM-5.3-Flash/Kimi-K2.6", 36, "per-image outcome only", "supervisor/IMAGE_AGENT_E2E_V3.md addendum table; report json /tmp/e2e3_real.json no longer exists", "NOT BACKED BY A PER-CALL FILE (report text only)"),
    (8080, "e2e sample: the SAME e2e3 run also sent each readable image's transcript to the REAL text proxy (the tool did not redirect it)", "chain/primary", "INFERRED >= 27 (one per successful image)", "n/a", "inferred from tools/image_agent_e2e3.py (no LLM_PROXY_URL override) and the 27 'full' rows in IMAGE_AGENT_E2E_V3.md", "NOT BACKED BY A FILE (inference)"),
    (8082, "e2e sample (tools/image_agent_e2e2.py --part real, 18 images x 1-2 models)", "MiMo-V2.6-Pro, Kimi-K2.6", "18-36", "n/a", "supervisor/IMAGE_AGENT_E2E_V2.md section B", "NOT BACKED BY A PER-CALL FILE (report text only)"),
    (8082, "probe v1 / list calls (GET /v1/models, earlier probe attempts)", "-", "not counted", "n/a", "session transcript lines ~9920+ (probe_vision_models.py invocations)", "NOT BACKED BY A FILE"),
    (8082, "replay of one image (2 runs, one vision call each) to look at a short reply", "MiMo-V2.6-Pro", 2, "200 x2", "session transcript lines 13524 and 13530", "TRANSCRIPT"),
    (8080, "replay of the same image: the agent's text classification went DIRECT to 8080 (no relay), both times 429 on the primary", "chain", "UNKNOWN (>= 2, more if the agent walked the chain)", "429 shown in the row reason", "session transcript line 13530", "NOT BACKED BY A FILE"),
    (8080, "ACCIDENT: I ran the agent's own test test_review_2026_10_05.py with the DEFAULT proxy URLs (webui /analyze with a white synthetic image) - it timed out after 120 s", "chain/vision fallback", "UNKNOWN (>= 1)", "timeout", "session transcript lines 12506-12507", "NOT BACKED BY A FILE"),
    (8080, "phase 4/8/10 era: tools/test_models, compare_models (5 prompts x 2 models), run_analysis --demo on invented leaks, real call_llm checks", "super-120b, gpt-oss-20b", "several tens (not counted)", "200s per PROGRESS.md", "PROGRESS.md lines 126, 266, 329; session transcript lines 551-834, 2512-3297", "NOT BACKED BY A PER-CALL FILE"),
]
for port, purpose, model, count, http, src, backed in AGG:
    add("NOT LOGGED", port, purpose, model, "n/a", http, "n/a", src, "-", backed, count, "AGGREGATE ROW: not one row per call")
fields = ["utc_timestamp", "port", "purpose", "requested_model", "returned_model", "http_status", "latency_s", "tokens", "source_file", "source_line", "backed_by", "count", "note"]
with open(OUT / "REAL_CALLS.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=fields)
    w.writeheader()
    w.writerows(ROWS)
per = [r for r in ROWS if not str(r["backed_by"]).startswith(("NOT", "TRANSCRIPT/NOT")) and "aggregate" not in str(r["backed_by"]).lower() and r["note"] != "AGGREGATE ROW: not one row per call"]
agg_file = [r for r in ROWS if "aggregate only" in str(r["backed_by"])]
tot = Counter()
day = Counter()
for r in per:
    tot[r["port"]] += 1
    d = r["utc_timestamp"][:10] if r["utc_timestamp"][:2] == "20" else (r["utc_timestamp"].split("mtime ")[1][:10] if "mtime" in r["utc_timestamp"] else "unknown-day (first pilot run, 2026-10-23 local)")
    day[(d, r["port"])] += 1
lines = ["# REAL_CALLS totals (generated by build_real_calls.py from the files named in REAL_CALLS.csv)", "",
         "## Per-call rows (one row per call, from a raw log or from tool output in the session transcript)", ""]
lines += [f"- port {p}: {n} calls" for p, n in sorted(tot.items())]
lines += ["", "## Per day (UTC date; rows without a timestamp use the file's mtime date; the first pilot run has only a local-time date)"]
lines += [f"- {d} port {p}: {n}" for (d, p), n in sorted(day.items())]
lines += ["", "## Aggregate rows that come from a JSON report (calls known per item, no per-call log): port 8082", f"- {sum(int(r['count']) for r in agg_file)} calls ({len(agg_file)} rows)"]
lines += ["", "## Calls with NO per-call file (aggregates; see the 'AGGREGATE ROW' lines of the CSV): listed, not summed"]
open(OUT / "REAL_CALLS_TOTALS.md", "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("\n".join(lines))
print("rows:", len(ROWS))
