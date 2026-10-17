
## [2026-10-17] PROPOSALS after phase 1 (proposer)

P1-A. Resolve NVIDIA_API_KEY status (required vs optional)
- What: owner states in AUDIT_LOG whether NVIDIA_API_KEY is required. Then check_env.py and L-001 agree (exit 0 when optional).
- Why: audit CONCERN 2; check_env exits 1 while L-001 says optional; contradiction will confuse later gates.
- Cost: minutes. Risk: low. Conflict with owner decisions: none (decision 9 uses nemotron, so the key is likely required by phase 4).

P1-B. Declare kill-switch names and pacing defaults in DECISIONS_LOCAL and OPEN_QUESTIONS_LOCAL
- What: record data/KILL_*.flag names, pacing ranges (2-5, 5-15) and ENABLE_BACKFILL/LIVE=True defaults as Q-KILL meanwhile-choices. Consider default False for BACKFILL/LIVE until phase 12, to fail toward caution.
- Why: audit CONCERN 1; undeclared choices; defaults ON conflict with the "fail toward caution" spirit.
- Cost: small doc edit, one-line config change. Risk: low. Conflicts: none; decision 18 pacing (5-15 s) is already consistent.

P1-C. Add a config test that locks safety invariants
- What: pytest asserting SITE_BASE_URL is loopback, ENABLE_AUTO_REPLY False, DASHBOARD_PORT not in {8080, 8081}, and that .env is gitignored.
- Why: these are the hard rules; a regression test guards them before fetch_page exists in phase 5.
- Cost: ~20 lines. Risk: none. Conflicts: none.

P1-D. Confirm stub files are empty placeholders and refresh RESUME.md before tagging
- What: run a check that placeholder modules contain no logic; fix the stale RESUME.md status.
- Why: audit CONCERNS 3 and 4; the tag should reflect true state.
- Cost: minutes. Risk: none. Conflicts: none.

P1-E. Early pyenv/interpreter note for agents (Q-PYENV)
- What: add an OPEN_QUESTIONS_LOCAL entry now so the phase 13 launcher choice (own agent venv vs project 3.11.9) is raised with the owner early; do not install agent dependencies yet.
- Why: image_agent needs paddleocr/tesseract; discovering this in phase 13 is costly.
- Cost: one entry. Risk: none. Conflicts: none.
