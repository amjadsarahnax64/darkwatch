# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 4
Source of criteria: `bash ../scripts/phase_section.sh 4`

- [x] Phase 3 closed (acceptance PASS; owner said continue; D-011 answer pending)
- [x] core/llm_client.py + core/model_health.py + config chain (P4.1-P4.4)
- [x] llm_failure_probe hook, tests/test_llm.py (P4.5)
- [x] tools/test_models.py/.sh, tools/compare_models.py
- [ ] acceptance phase 4, auditor, proposer, tag
- [ ] P4.M1 real call through the proxy (BLOCKED: proxy 8080 not running in this session -> owner starts it, then run tools/test_models.sh and tools/compare_models.py)
- [ ] P4.M2 owner confirms phase 4

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
