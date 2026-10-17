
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

## Phase 2 proposals (proposer, 2026-10-17)

P2-A. Fix the raw_leaks immutability design for dedup: UPSERT-friendly path
- What: add core/db.py helper `insert_raw_leak(conn, ...)` that does SELECT-then-INSERT inside one transaction (BEGIN IMMEDIATE) and returns existing id on duplicate; tell phases 6-7 to use only it.
- Why: D-007 makes INSERT OR IGNORE abort too; a naive scraper (phase 6) would crash a batch, violating "a failed item never stops a batch". Race between backfill and Live is also possible.
- Cost: ~25 lines + 2 tests. Risk: low. Conflicts: none.

P2-B. Extend immutability tests to every bypass family
- What: pytest cases for INSERT OR REPLACE (done), REPLACE via a different conflict key, UPDATE of source_post_id, DROP TRIGGER attempt on the app connection, and UPDATE allowed on hidden-content columns.
- Why: the first audit found a bypass the tests missed; the same mindset should cover the remaining paths. Also assert that agent-loaded init_db tables do not weaken triggers.
- Cost: ~40 lines. Risk: none. Conflicts: none.

P2-C. Make the watchlist review easy for the owner (P2.M1 / D-006)
- What: generate a read-only report (tools or stdout, not committed data) listing the 116 entries grouped by type with my-own-wording names flagged (e.g. Augusta Victoria, Nablus national hospital), plus add a yaml-vs-DB drift test and a test for duplicate (term_type, canonical) after normalization.
- Why: D-006 admits some Arabic names are the builder's wording; the owner should approve them before they drive filtering and alerts in phase 8.
- Cost: small script + test. Risk: low. Conflicts: none (owner approves content).

P2-D. Schema migration/versioning before more phases touch the DB
- What: add PRAGMA user_version plus a tiny `migrate()` in init_db, and a test that init_db is idempotent on an existing DB.
- Why: phases 3-13 will add columns (OPEN-n answers, extra alerts columns); without a version marker changes will be ad hoc and risk touching agent-owned tables. Also keep a note that agent tables stay agent-managed.
- Cost: ~30 lines. Risk: low. Conflicts: none; consistent with D-005 (additions only).

P2-E. Record the checkpoints deviation as an OPEN question
- What: add OPEN_QUESTIONS_LOCAL entry: checkpoints has no page column (D-005) while the checklist expects resume-by-page; propose key convention `backfill:<forum>:page` and test resume from a stored value now rather than in phase 7.
- Why: audit CONCERN; cheap to settle before the backfill code exists.
- Cost: one entry + one test. Risk: none. Conflicts: none.
