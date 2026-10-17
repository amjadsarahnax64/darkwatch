# TODO -- current phase checklist (rewrite at the start of each phase; keep done items ticked)

Current phase: 1
Source of criteria: `bash ../scripts/phase_section.sh 1`

- [x] Session start read order done (CLAUDE.md > Session start)
- [x] Step 1: folder skeleton + docs/ copy
- [ ] Step 2: venv 3.11.9, requirements.txt, pip install, playwright chromium, tools/check_system_deps.py
- [ ] Step 3: .env.example names, tools/check_env.py
- [ ] P1.1 venv 3.11.x at .venv
- [ ] P1.2 .env.example names only; .env gitignored
- [ ] P1.3 data/ exists
- [ ] P1.4 core/config.py kill switches (reply/backfill/live), geo 0.70/0.30, DASHBOARD_PORT 8090
- [ ] P1.5 requirements.txt
- [ ] P1.6 .gitignore + tests/ dir
- [ ] P1.M owner confirms phase 1 (MANUAL)

## Later phases (do not start before the owner confirms the previous one; details: ../spec/PHASES.md)
1 Skeleton/env | 2 Database + watchlist | 3 Safety layer | 4 LLM access | 5 Site access | 6 Read-only scraping | 7 Backfill |
8 Prelim analysis + geo + reply filter | 9 Reply + hidden content | 10 Full analysis + Palestine | 11 Dashboard |
12 Live Monitor + schedule | 13 Agents integration (then PILOT automatically) | 14 Evaluation
