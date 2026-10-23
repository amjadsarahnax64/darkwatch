# CLAIMS_VS_FILES - every factual claim of my last reports, the file/command that proves it, and whether I re-ran it just now

Reports covered: (R1) the pre-pilot workflow report (D-064 chain, image/link/rehearsal, evidence bundle), (R2) the correction report on the refusal and the 325 undecided links, (R3) the evidence-pack report (300-leak run, zips).
"Re-ran now" = executed during this audit (2026-10-23, HEAD 7669d50); the output is pasted below the table or in recheck_output*.txt. "Read now" = I opened the file/DB just now. **UNPROVABLE** = no file backs it.

| # | Claim (report) | Proof (command / file) | Re-ran / read now | Result |
|---|---|---|---|---|
| 1 | "844 tests pass" (R1) | `.venv/bin/pytest -q -p no:cacheprovider` | **RE-RAN NOW** (full suite, once) | `844 passed in 426.41s` (raw tail below) |
| 2 | "acceptance --phase 13: 22/22, 0 warn" (R1) | `python3 ../acceptance/run_acceptance.py --build . --phase 13` | **RE-RAN NOW (once)** | **21 pass, 0 fail, 1 warn, RESULT PASS (automatic part)**. The warn is G15 "git tree not clean: 1 path": the path is this audit folder (uncommitted while I ran it). I did not re-run after committing (you asked for one run), so "22/22 with 0 warn" is **not re-demonstrated now**; it was true at the end of the previous task (tree clean) per my transcript only |
| 3 | Chain = super, ultra, lightning, gpt-oss in that order, allow-list identical (R1) | `core/config.py` lines 52-58, `tests/test_text_chain.py::test_defaults_are_the_four_names_in_the_owners_order` | read now (recheck_output2.txt) + covered by the suite run | true |
| 4 | "24 tests for the chain" (R1) | `pytest --collect-only tests/test_text_chain.py` | re-ran now | **30 now** (6 were added by the auditor follow-up after I wrote "24"); the 24 was true at that moment |
| 5 | 8080 lists ONE model (the primary) (R1) | `evidence/pilot_workflow_2026-10-23/text_chain_real_report.json` key `models_listed_by_8080` | read now | `{'models': [{'id': 'nvidia/nemotron-3-super-120b-a12b'}]}` |
| 6 | Real chain run: 18 calls, primary 429 x9, ultra answered x9, max latency 44.65 s (R1) | `evidence/pilot_workflow_2026-10-23/text_chain_real_calls.jsonl` | read now | `Counter({primary 429: 9, ultra 200: 9})`; max 44.65 (recheck_output.txt) |
| 7 | "6 labels all by ultra, all degraded" (R1) | same folder `text_chain_real_report.json` labels | read now | 6 labels, model ultra, `needs_reanalysis=1` |
| 8 | Image workflow: 16 cases all PASS (R1) | `evidence/pilot_workflow_2026-10-23/results.csv` | read now | `('image','PASS'): 16` |
| 9 | Link workflow: 24 PASS + 2 explained deviations (R1) | same file | read now | `('link','PASS'): 24, ('link','DEVIATION(explained)'): 2` |
| 10 | Rehearsal: 6 posts, 3 leaks per round, 6/25 and 5/25 reads, PILOT_DONE each round, gate closed (R1) | `summary.json` key `rehearsal_rounds` | read now | `[(0,3,6,True,False),(1,6,5,True,False)]` (round, cumulative leaks, reads, pilot_done, gate_open_after) |
| 11 | SIGKILL mid-run: 11 success / 9 in_progress / 140 queued then 160/160 once (R1) | `summary.json` key `link_kill` | read now | matches |
| 12 | Discord was dry-run, 3 messages, nothing sent (R1) | `evidence/pilot_workflow_2026-10-23/` (big copy: `~/DarkWebProject/evidence/pilot_workflow_2026-10-23/discord_dryrun.txt`) | read now | 3 lines. "Nothing sent" is true by construction of the switch (no network call in the dry-run branch, core/discord_notify.py); UNPROVABLE from a log that no Discord request happened |
| 13 | `verify_workflow_claims.py` 20/20 (R1) | `python3 tools/verify_workflow_claims.py evidence/pilot_workflow_2026-10-23` | **RE-RAN NOW** | `ALL 20 CLAIMS PASS (exit 0)` |
| 14 | "Small evidence bundle 184 KB" (R1) | `du -sh evidence/pilot_workflow_2026-10-23` | re-ran now | 184K |
| 15 | Auditor: 0 CRITICAL/HIGH, 5 MEDIUM, 6 LOW; M1,M2,M4,M5,L1,L3,L4 fixed (R1) | `../supervisor/AUDIT_LOG.md` section "Pre-pilot workflow task audit" (line 239) + tests named `test_audit_*` in tests/test_text_chain.py | read now (section exists) | the auditor's text is a subagent report written by a model I launched; fixes are covered by the suite |
| 16 | "31 calls to 8080 of 40 allowed; 4 to 8082" (R1) | `REAL_CALLS.csv`, `REAL_CALLS_TOTALS.md` | **built now** from raw logs | per-call-backed 8080 = **31** (matches the number), 8082 = 134 per-call rows. **But the figures are NOT the true totals**: many real calls have no per-call log (see CORRECTIONS.md A2). The "4 to 8082" is the retained evidence run only; the first (deleted) run added 4 |
| 17 | "real-host counter stays 0" (R1,R3) | `core/request_budget.py count_real` | read now | **misleading, see REAL_SITE_REQUESTS.txt**: the counter does not exist in `data/`; real site contacted 6 times on 2026-10-17 |
| 18 | Evidence pack: 1229 items, 3 mismatches, 20/20 claims (R3) | `evidence/agents_full_e2e_2026-10-23/{results.csv,mismatches.csv}`, `python3 tools/verify_claims.py evidence/agents_full_e2e_2026-10-23` | **RE-RAN NOW** | 1229 rows (1226 PASS, 3 FAIL); `ALL 20 CLAIMS PASS (exit 0)` |
| 19 | Palestine signal TP 62 / FP 2 / FN 0 / TN 82 (R3) | `summary.json` key `palestine_signal` | read now | identical; FP = image 68 (rotated) and 96 (tiny) |
| 20 | Caps: 9 total, 3 per leak, 91 refusals, no URL in the log (R3) | `summary.json` key `caps` | read now | `{'enqueued_total': 9, 'max_per_leak': 3, 'refused_logged': 91, 'log_has_url': False}` |
| 21 | 204 images, 705 links, 0 benign, 291 rejected, 89 darknet, 325 undecided retryable (R2,R3) | sqlite on `evidence/agents_full_e2e_2026-10-23/data/darkwatch.db` | **RE-RAN NOW** (query in recheck_output.txt) | `(705, 325, 291, 89, 0)`; images 204; image_review analysed 183 / rejected 14 / unreadable 7; integrity ok |
| 22 | 22 real calls in the evidence run; call n=18 MiMo reply 23 chars flagged "refusal_phrase"; n=19 363 chars (R2,R3) | `evidence/agents_full_e2e_2026-10-23/real_sample_calls.jsonl` | read now | confirmed (the literal 23-char text is NOT stored anywhere: **UNPROVABLE what it said**); real:12 DB row has `purpose_preamble_used:MiMo-V2.6-Pro`, attempts 1 |
| 23 | Replays: 2 runs, 1 vision call each, did not reproduce (R2) | session transcript lines 13524 and 13530 (`/home/Tesla/.claude/projects/-home-Tesla-DarkWebProject-build-claude/1dcb6567-....jsonl`) | read earlier in this audit | confirmed in the transcript only (no log file) |
| 24 | Zips: 222 MB full, 0.55 MB review, secrets removed (R3) | `ls -la ~/DarkWebProject/evidence/*.zip`, `scan_report.json` | re-ran now | 222079625 and 551569 bytes. Scan verdict is **REVIEW** (3 `.edu.ps` domains with invented usernames + 1 random onion-like fragment), not "clean" |
| 25 | "Phase 6 capture was owner-authorised, 5+1 requests" (corrections here) | `data/capture_request_count.txt`, `DECISIONS_LOCAL.md D-022..D-024`, `PROGRESS.md` | read now | in REAL_SITE_REQUESTS.txt |
| 26 | "I never touched ../agents, never opened the gate, never pushed, never tagged" | `git status` of ../agents is outside this repo; `ls data` shows no gate flag; `git tag` unchanged list; `git log` | partly read now | gate flags absent (read now); tags are the 15 phase tags from before this session's work (I did not create new ones; `git tag` output in recheck_output2.txt); **push: UNPROVABLE from files in this repo** (I never ran `git push`; remote state not inspected); **../agents untouched:** `python3 ../scripts/make_manifests.py /home/Tesla/DarkWebProject --verify` re-ran now: `ok agents/MANIFEST.sha256 (123 files)`, `ok spec/MANIFEST.sha256 (53 files)`, `ok supervisor/context_manifest.sha256 (5 files)`; the agent files' mtime is 2026-10-23 00:31 local (the owner's patch-3 application), i.e. before my later runs. A passing manifest shows no drift from the owner's last manifest; it cannot show what happened before that refresh |
| 27 | "No secret in the committed evidence" | `scan_report.json` in each bundle; `grep` patterns in tools/package_evidence.py | read now | scans found no key/webhook patterns; the `.gate_key`/`*.flag` files were deleted from the big folder before zipping |

## Raw tail of the full suite (run now)
```
........................................................................ [ 85%]
........................................................................ [ 93%]
....................................................                     [100%]
844 passed in 426.41s (0:07:06)
```

## Raw tail of acceptance --phase 13 (run now)
```
MANUAL  P11.M4 MANUAL Integration phase confirmed (whole-project sign-off moves to phase 14)
          -> Final stop.
MANUAL  N13.M1 MANUAL PILOT per PILOT_GATE.md (automatically as soon as the PILOT_GATE.md conditions are met; no signature): 2-3 real leaks, stored, analysed, replied to if queued (replies run continuously, paced), shown on dashboard, then 
          -> Owner reviews and decides next step.
PASS    N13.1  AUTO   pilot runner caps itself: PILOT_MAX_LEAKS (<= 3) exists and PILOT_DONE.flag is written after the pilot
----------------------------------------------------------------------
AUTO/HOOK: 21 pass, 0 fail, 1 warn, 0 skip of 22 | MANUAL pending: 5
RESULT: PASS (automatic part)  -- owner must still sign off every MANUAL item
```

## recheck_output.txt (queries run now against the evidence files)
```
== agents_full_e2e evidence (the 300-leak run) ==
images: [(204,)]
links total/retryable=1/rejected(q_ok=0,retryable=0)/darknet(q_kind onion,i2p)/benign: [(705, 325, 291, 89, 0)]
link status/verdict: [('success', 'unknown', 705)]
image_review: [('analysed', 183), ('rejected', 14), ('unreadable', 7)]
integrity: [('ok',)]
results.csv rows: 1229 Counter({'PASS': 1226, 'FAIL': 3})
mismatches.csv: [('image:68', 'palestine_false_positive'), ('image:96', 'palestine_false_positive'), ('real:2', 'accuracy<0.97 (RTL column/separator order differs; content read correctly)')]
palestine_signal: {'tp': 62, 'fp': 2, 'fn': 0, 'tn': 82, 'precision': 0.9688, 'recall': 1.0}
caps: {'enqueued_total': 9, 'max_per_leak': 3, 'refused_logged': 91, 'used_before': 0, 'log_has_url': False}
kill: {'killed_image_worker': True, 'after_kill_image_states': {'in_progress': 2, 'queued': 20, 'success': 8}, 'final_image_states': {'success': 30}, 'max_image_attempts': 2, 'image_rows': 30, 'link_rows': 1500, 'link_unfinished': 0, 'link_distinct': 1500}
idempotency before==after: True
real_sample: {'calls': 22, 'budget': 60, 'items': 20, 'outcomes': {'refusal_phrase': 1, 'answered': 21}, 'returned_names': ['GLM-5.3-Flash', 'MiMo-V2.6-Pro'], 'max_latency_s': 27.02}
real_sample_calls.jsonl: 22 Counter({'answered': 21, 'refusal_phrase': 1}) call n=18: [{'n': 18, 'ts': '2026-10-23T03:14:58', 'asked_model': 'MiMo-V2.6-Pro', 'returned_model': 'MiMo-V2.6-Pro', 'http': 200, 'latency_s': 14.48, 'outcome': 'refusal_phrase', 'reply_chars': 23}]
real:12 row: [('success', 'MiMo-V2.6-Pro', 1, 'purpose_preamble_used:MiMo-V2.6-Pro')]
== pilot_workflow evidence ==
results.csv rows: 48 Counter({('link', 'PASS'): 24, ('image', 'PASS'): 16, ('rehearsal', 'PASS'): 6, ('link', 'DEVIATION(explained)'): 2})
mismatches.csv rows: 2
checks: 33 all ok: True
text_chain_real: {'calls': 18, 'outcomes': {'answered': 9, 'http_429': 9}, 'answered_by': ['nvidia/nemotron-3-ultra-550b-a55b'], 'max_latency_s': 44.65, 'pending_leaks': 0, 'degraded': 6}
real_image: {'vision_calls': 4, 'text_calls': 7}
link_kill: {'after_kill': {'in_progress': 9, 'queued': 140, 'success': 11}, 'final': [['success', 160, 160, 1]]}
labels: [('nemotron-3-ultra-550b-a55b', 1, 'palestine'), ('nemotron-3-ultra-550b-a55b', 1, 'palestine'), ('nemotron-3-ultra-550b-a55b', 1, 'not_applicable'), ('nemotron-3-ultra-550b-a55b', 1, 'israel_only'), ('nemotron-3-ultra-550b-a55b', 1, 'not_applicable'), ('nemotron-3-ultra-550b-a55b', 1, 'pale
rehearsal labels: [('nvidia/nemotron-3-ultra-550b-a55b', 1, 'israel_only'), ('nvidia/nemotron-3-ultra-550b-a55b', 1, 'not_applicable'), ('nvidia/nemotron-3-ultra-550b-a55b', 1, 'palestine'), ('nvidia/nemotron-3-ultra-550b-a55b', 1, 'palestine'), ('nvidia/nemotron-3-ultra-550b-a55b', 1, 'palestine'),
rehearsal alerts: [(3,)]
link db: benign/total, tier2: [(163, 186)] [('complete', 171), ('failed', 2), ('not_attempted', 10), ('partial', 3)]
image db: kinds of status: [('failed', 0, 4), ('failed', 1, 1), ('success', 0, 11)]
== fresh verify scripts ==
ALL 20 CLAIMS PASS (exit 0 )
ALL 20 CLAIMS PASS (exit 0 )
```

## recheck_output2.txt
```
--- ls zips
222079625 /home/Tesla/DarkWebProject/evidence/agents_full_e2e_2026-10-23.zip
551569 /home/Tesla/DarkWebProject/evidence/agents_full_e2e_2026-10-23_review.zip
--- du small bundle
184K
--- chain tests collected
30 tests collected in 0.16s
--- config chain
38:# Known text models in the ORIGINAL chain order of 04_LLM_MODELS.md (ultra, super, lightning, gpt-oss),
41:    "nvidia/nemotron-3-ultra-550b-a55b",
42:    "nvidia/nemotron-3-super-120b-a12b",
43:    "nvidia/nemotron-3.5-lightning-30b-a3b",
44:    "openai/gpt-oss-20b",
52:LLM_PRIMARY = "nvidia/nemotron-3-super-120b-a12b"
55:    "nvidia/nemotron-3-ultra-550b-a55b",
56:    "nvidia/nemotron-3.5-lightning-30b-a3b",
--- 8080 models listed
{'models': [{'id': 'nvidia/nemotron-3-super-120b-a12b'}]}
--- primary calls in chain log
Counter({('nemotron-3-super-120b-a12b', 429): 9, ('nemotron-3-ultra-550b-a55b', 200): 9})
--- discord dry-run lines
3
--- rehearsal rounds
[(0, 3, 6, True, False), (1, 6, 5, True, False)]
--- audit sections
216:## Phase III audit (2026-10-22, auditor, read-only; run_pilot / open_pilot_gate / site_guard TTL / 2 test files)
228:## Full-E2E task audit (2026-10-23, d387363..HEAD, read-only; no network/model calls)
239:## Pre-pilot workflow task audit (2026-10-23, auditor, read-only, no network)
--- scan report (evidence pack)
{'scan_verdict': 'REVIEW', 'non_synthetic_hosts': ['di3cazmfhnrmckswjenj5innk5dfzu47'], 'emails_outside_synthetic_domains': ['alquds.edu.ps', 'birzeit.edu.ps', 'najah.edu.ps']}
--- git state
7669d50 RESUME: pre-pilot workflow task complete
phase-1-done phase-10-done phase-11-done phase-12-done phase-12-hardened phase-12-hardened-2 phase-13-done phase-2-done phase-3-done phase-4-done phase-5-done phase-6-done phase-7-done phase-8-done phase-9-done 
```
