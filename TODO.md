# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 13 (owner GO 2026-10-18, lean mode)
Source of criteria: `bash ../scripts/phase_section.sh 13`

- [x] step 1 P12-D backup tool (+restore test)
- [x] step 2 P1-E agent interpreter / venv decision (Q-PYENV)
- [x] step 3 P5-C login cap cross-process (verify / fix)
- [x] step 4 P10-D/P11-C image caps 3/leak 9 total + image_analysis_log.jsonl
- [x] step 5 integrate ImageAgent + LinkAgent as tools/worker.py subprocesses (P11.1-P11.6), agent code read-only
- [x] step 6 tools/open_pilot_gate.py, L6-05/L1-09 (PILOT_DONE.flag from code), L6-06 (gate flag content, reply key not hardcoded), N13.1
- [x] step 7 P12-E Discord policy (critical Palestine only, hourly cap, compact)
- [x] step 8 P9-A preflight_reply.py, L6-08, L6-09/L2-09, L6-10, L5-03
- [x] end: full suite once, acceptance --phase 13, ONE auditor, proposer, commit, tag_phase.sh 13, STOP (no gate opening, no real site, no push)

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
