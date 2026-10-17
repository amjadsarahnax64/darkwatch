# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 7
Source of criteria: `bash ../scripts/phase_section.sh 7`

- [x] Phase 6 confirmed by owner; raw HTML purged; fixtures stay untracked
- [x] core/backfill.py + core/checkpoints.py + tools/run_backfill.py + backfill_run hook + tests/test_backfill.py (mock only)
- [x] acceptance phase 7 PASS, auditor (CRITICAL-1 fixed), proposer, tag
- [ ] N7.M1 (mock: completes, resumes after kill, dynamic page count) and P7.M2 owner checks

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
