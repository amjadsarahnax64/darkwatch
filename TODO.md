# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 11
Source of criteria: `bash ../scripts/phase_section.sh 11`

- [x] Phase 10 closed by the owner (P10-C approved, P10-D conditions)
- [x] alert states (columns + migration + triggers + core/alert_states.py)
- [x] dashboard (loopback only, offline, escaped) + tools/run_dashboard.py + tests with a real server
- [x] acceptance phase 11 PASS, auditor (D-041), proposer, tag
- [ ] owner manual checklist (P10.M1, P10.M2, P10.M3, N11.M1) - show it before finishing

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
