# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 5
Source of criteria: `bash ../scripts/phase_section.sh 5`

- [x] mock forum + conftest fixture (tests/mock_forum/server.py)
- [x] core/site_guard.py, core/fetch.py (P5.1 P5.2 N5.1)
- [x] adapters/darkforums/auth.py, selectors, login_manual.py, verify_session.py (P5.3 P5.4)
- [x] tests: test_fetch_guard.py, test_auth.py (101 tests pass)
- [x] acceptance phase 5 PASS, auditor (C1 fixed), proposer, tag
- [ ] P5.M1 / N5.M0 / P5.M2 / P5.M3 owner checks

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
