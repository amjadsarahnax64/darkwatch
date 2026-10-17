# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 2
Source of criteria: `bash ../scripts/phase_section.sh 2`

- [x] Session start read order done
- [x] Step 5: core/db.py (15 tables + view, WAL, triggers), acceptance_hooks.init_db
- [x] Step 6: config/watchlist.yaml, scripts/seed_watchlist.py, core/normalize.py
- [ ] P2.1 P2.2 P2.3 P2.4 P2.6 P2.7 (hooks) / P2.5 (AUTO)
- [ ] P2.M1 owner reviews 3-tier design + site_interactions; N2.M0 watchlist count; P2.M2 owner confirms

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
