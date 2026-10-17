# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 6
Source of criteria: `bash ../scripts/phase_section.sh 6`

- [x] Phase 5 confirmed by owner
- [x] tools/capture_samples.py + sanitize_html.py + tests/test_capture.py (mock only)
- [x] capture done (6/6 requests), lock released
- [ ] owner reviews fixtures, says commit; raw purge only on owner word
- [x] list_scraper / thread_scraper / dedup (P6.1-P6.4)
- [x] acceptance phase 6 PASS, auditor, proposer
- [ ] P6.M1 live smoke (owner), P6.M2 owner confirms

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
