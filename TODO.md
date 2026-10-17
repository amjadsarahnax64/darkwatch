# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 3
Source of criteria: `bash ../scripts/phase_section.sh 3`

- [x] Phase 2 confirmed by owner (acceptance re-run PASS 2026-10-17)
- [ ] core/rate_limiter.py + core/discord_notify.py (P3.2 P3.3 P3.4 P3.5 P3.10)
- [ ] core/block_detector.py: detector + handle_block + startup guard (P3.6 P3.7 P3.8 P3.9)
- [ ] acceptance_hooks.py phase-3 hooks (P3.1), pytest for phase 3
- [ ] acceptance phase 3, auditor, proposer, tag
- [ ] P3.M1 Discord reaches real channel (owner); P3.M2 owner confirms phase 3

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
