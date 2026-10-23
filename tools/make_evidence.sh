#!/usr/bin/env bash
# Re-verify the evidence of DarkWatch OFFLINE (no network, no proxy, no .env, no model call, nothing written outside /tmp). Read-only.
#   bash tools/make_evidence.sh            # from the build folder; prints PASS / FAIL / SKIP per item, exit 1 if any FAIL
# Index of what each item proves and does NOT prove: docs/TESTING_EVIDENCE.md. The full test suite is NOT run here (7 min):
#   nice -n 10 .venv/bin/pytest -q -p no:cacheprovider
set -u
cd "$(dirname "$0")/.." || exit 2
EVID="${DARKWATCH_EVIDENCE_DIR:-$HOME/DarkWebProject/evidence}"
PY="${PYTHON:-python3}"
fail=0
row() { printf '%-5s %s\n' "$1" "$2"; [ "$1" = FAIL ] && fail=1; return 0; }
run() {  # run LABEL cmd...  -> PASS if exit 0, with the last non-empty line of output
  local label="$1"; shift
  local out; out="$("$@" 2>&1)"; local rc=$?
  row "$([ $rc -eq 0 ] && echo PASS || echo FAIL)" "$label :: $(printf '%s' "$out" | grep -v '^$' | tail -1 | cut -c1-110)"
}
need() { [ -e "$1" ] || { row SKIP "$2 (missing: $1)"; return 1; }; }

echo "== evidence re-check $(date -u +%FT%TZ) in $(pwd) =="
if need "$EVID/agents_full_e2e_2026-10-23/verify_claims.py" "agents full e2e (300 leaks / 204 images / 705 links)"; then
  run "agents_full_e2e claims" "$PY" "$EVID/agents_full_e2e_2026-10-23/verify_claims.py" "$EVID/agents_full_e2e_2026-10-23"
fi
run "pilot_workflow claims (small bundle in git)" "$PY" tools/verify_workflow_claims.py evidence/pilot_workflow_2026-10-23
if need "$EVID/pilot_workflow_2026-10-23" "pilot_workflow full bundle"; then
  run "pilot_workflow claims (full bundle)" "$PY" tools/verify_workflow_claims.py "$EVID/pilot_workflow_2026-10-23"
fi
# ledgers: the real-site ledger must hold exactly the 6 historical phase-6 contacts (until the pilot runs); the model ledger only ever grows
if [ -f data/real_site_requests.jsonl ]; then
  n=$(wc -l < data/real_site_requests.jsonl); hosts=$("$PY" -c "import json,sys;print(sorted({json.loads(l).get('host') for l in open('data/real_site_requests.jsonl')}))")
  row "$([ "$n" -ge 6 ] && echo PASS || echo FAIL)" "real-site ledger: $n lines, hosts $hosts (6 = the phase-6 contacts of 2026-10-17; more = a pilot happened)"
else row FAIL "real-site ledger missing (run_pilot refuses without it)"; fi
if [ -f data/model_calls.jsonl ]; then
  row INFO "model ledger: $("$PY" -c "import json,collections;c=collections.Counter((json.loads(l)['event'],json.loads(l)['port']) for l in open('data/model_calls.jsonl'));print(dict(c))")"
else row SKIP "model ledger absent (no real model call recorded since D-066)"; fi
# the metrics tool on the synthetic bundle: must print the SYNTHETIC banner
if need "$EVID/agents_full_e2e_2026-10-23/data/darkwatch.db" "evaluate on the synthetic DB"; then
  out="$(nice -n 10 .venv/bin/python tools/evaluate.py --source-kind synthetic --db "$EVID/agents_full_e2e_2026-10-23/data/darkwatch.db" 2>&1)"
  echo "$out" | grep -q "DATA KIND: SYNTHETIC" && row PASS "evaluate.py prints the SYNTHETIC banner" || row FAIL "evaluate.py banner missing"
fi
# the zips the owner copied out of WSL: print the hashes to compare on the other side
for z in "$EVID"/*.zip; do [ -f "$z" ] && row INFO "sha256 $(sha256sum "$z" | cut -c1-16)... $(basename "$z")"; done
# git state
row INFO "git HEAD $(git rev-parse --short HEAD); dirty files: $(git status --short | wc -l); tag phase-13-done -> $(git rev-list -n1 --abbrev-commit phase-13-done 2>/dev/null || echo missing)"
[ "$fail" -eq 0 ] && echo "ALL CHECKS PASS (INFO/SKIP lines are not checks)" || echo "SOME CHECKS FAILED"
exit "$fail"
