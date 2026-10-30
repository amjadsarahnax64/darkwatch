# PROGRESS -- append-only log of the builder (build_claude)

Rules: append only (use `bash ../scripts/log_progress.sh`). Never edit, reorder or delete earlier lines (the checker reads git history: G6).
Write an entry after EVERY step: date, phase, what was done, files, tests run and result, decisions, next step.
A step = one small unit of work (one file, one function, one fix). The entry below is only the TEMPLATE (inside a code fence, ignored by the checker).

```
## [YYYY-MM-DD HH:MM] Phase N -- short title
- What: what you did in this step
- Files: files created or changed
- Tests: exact command and result (or "none yet: reason")
- Decisions: choices made (also in DECISIONS_LOCAL.md) or "none"
- Next: the exact next step
```

## Entries (newest last)

## [2026-10-17 17:21] Phase 1 -- Step 1: folder skeleton and docs copy
- What: Step 1: folder skeleton and docs copy
- Files: adapters/ core/ dashboard/ config/ evaluation/ tools/ tests/ data/ docs/ (placeholders), TODO.md, RESUME.md
- Tests: find . -type d lists all architecture folders: OK
- Decisions: D-001 reset of stale state
- Next: Step 2: venv + requirements + deps

## [2026-10-17 17:25] Phase 1 -- Steps 2-3: venv 3.11.9, pinned requirements, deps check, check_env, co
- What: Steps 2-3: venv 3.11.9, pinned requirements, deps check, check_env, config kill switches, test
- Files: requirements.txt tools/check_system_deps.py tools/check_env.py core/config.py tests/test_skeleton.py .env.example OPEN_QUESTIONS_LOCAL.md
- Tests: pytest 3 passed; check_system_deps all OK; import line prints ok; check_env: NVIDIA_API_KEY MISSING (L-001)
- Decisions: L-001 treat NVIDIA key optional
- Next: run phase 1 acceptance

## [2026-10-17 17:26] Phase 1 -- Acceptance PASS, audit PASS, audit concerns fixed, proposals written
- What: Acceptance PASS, audit PASS, audit concerns fixed, proposals written
- Files: RESUME.md DECISIONS_LOCAL.md OPEN_QUESTIONS_LOCAL.md tools/check_env.py PROPOSALS.md
- Tests: run_acceptance --phase 1: 21 pass 0 fail; auditor PASS no CRITICAL; pytest 3 passed
- Decisions: D-002, D-003, L-002
- Next: tag phase 1, stop for owner

## [2026-10-17 17:37] Phase 2 -- Steps 5-6: main DB schema, agent table bootstrap, watchlist yaml + see
- What: Steps 5-6: main DB schema, agent table bootstrap, watchlist yaml + seed, normalize
- Files: core/db.py core/normalize.py scripts/seed_watchlist.py config/watchlist.yaml acceptance_hooks.py tests/test_db.py phases/02*/NOTES.md DECISIONS_LOCAL.md
- Tests: pytest 10 passed; seed: 116 rows == 116 yaml items; init_db makes 15 tables, WAL
- Decisions: D-004 D-005 D-006
- Next: run phase 2 acceptance

## [2026-10-17 17:38] Phase 2 -- Audit fix: block INSERT OR REPLACE on raw_leaks
- What: Audit fix: block INSERT OR REPLACE on raw_leaks
- Files: core/db.py tests/test_db.py DECISIONS_LOCAL.md
- Tests: pytest 10 passed incl. REPLACE case
- Decisions: D-007
- Next: re-run acceptance, proposer, tag

## [2026-10-17 17:38] Phase 2 -- Phase 2 final: acceptance PASS, audit fixed, proposals written
- What: Phase 2 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md PROPOSALS.md
- Tests: run_acceptance --phase 2: 22 pass 0 fail; pytest 10 passed
- Decisions: none new
- Next: tag phase 2, stop for owner

## [2026-10-17 17:49] Phase 2 -- Watchlist alias qualification and Arabic aliases (D-008)
- What: Watchlist alias qualification and Arabic aliases (D-008)
- Files: config/watchlist.yaml DECISIONS_LOCAL.md RESUME.md
- Tests: seed: 116 rows == 116 yaml items; pytest 10 passed
- Decisions: D-008
- Next: acceptance phase 2, stop for owner

## [2026-10-17 17:53] Phase 2 -- hint_only watchlist, duplicate-safe raw_leaks insert (D-009)
- What: hint_only watchlist, duplicate-safe raw_leaks insert (D-009)
- Files: config/watchlist.yaml core/db.py scripts/seed_watchlist.py tests/test_db.py DECISIONS_LOCAL.md RESUME.md
- Tests: pytest 12 passed; seed 116 rows, 24 hint_only
- Decisions: D-009
- Next: run acceptance phase 2, then phase 3

## [2026-10-17 17:55] Phase 3 -- Safety layer: rate limiter, block detector, Discord notify, hooks, tes
- What: Safety layer: rate limiter, block detector, Discord notify, hooks, tests
- Files: core/rate_limiter.py core/block_detector.py core/discord_notify.py acceptance_hooks.py tests/test_safety.py phases/03*/NOTES.md DECISIONS_LOCAL.md
- Tests: pytest 40 passed
- Decisions: D-010
- Next: run acceptance phase 3

## [2026-10-17 17:58] Phase 3 -- Detector hardening after audit (markup-only captcha, chrome-only text,
- What: Detector hardening after audit (markup-only captcha, chrome-only text, challenge pages, window rule)
- Files: core/block_detector.py tests/test_safety.py DECISIONS_LOCAL.md
- Tests: pytest 50 passed
- Decisions: D-011
- Next: re-run acceptance phase 3, proposer, tag

## [2026-10-17 17:59] Phase 3 -- Phase 3 final: acceptance PASS, audit fixed, proposals written
- What: Phase 3 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md PROPOSALS.md tools/test_discord.py
- Tests: run_acceptance --phase 3: 25 pass 0 fail; pytest 50 passed
- Decisions: none new
- Next: tag phase 3, stop for owner

## [2026-10-17 18:05] Phase 3 -- Discord: no URL leak, fixed alert format, send_test_alert tool
- What: Discord: no URL leak, fixed alert format, send_test_alert tool
- Files: core/discord_notify.py core/block_detector.py tools/send_test_alert.py tests/test_safety.py DECISIONS_LOCAL.md
- Tests: pytest 52 passed
- Decisions: D-012
- Next: run the test alert once, report to owner

## [2026-10-17 18:23] Phase 4 -- LLM client, model_health, configurable chain, model test and compariso
- What: LLM client, model_health, configurable chain, model test and comparison tools
- Files: core/llm_client.py core/model_health.py core/config.py acceptance_hooks.py tools/test_models.py tools/test_models.sh tools/compare_models.py tests/test_llm.py DECISIONS_LOCAL.md
- Tests: pytest 62 passed; real proxy test: connection refused on 127.0.0.1:8080 (proxy not running), table not produced
- Decisions: D-013
- Next: acceptance phase 4

## [2026-10-17 18:25] Phase 4 -- Audit follow-up: no retries on 404/402
- What: Audit follow-up: no retries on 404/402
- Files: core/llm_client.py tests/test_llm.py DECISIONS_LOCAL.md
- Tests: pytest 63 passed
- Decisions: D-014
- Next: acceptance, proposer, stop

## [2026-10-17 18:25] Phase 4 -- Phase 4 final: acceptance PASS, audit ok, proposals, L-003
- What: Phase 4 final: acceptance PASS, audit ok, proposals, L-003
- Files: RESUME.md OPEN_QUESTIONS_LOCAL.md PROPOSALS.md
- Tests: run_acceptance --phase 4: 20 pass 0 fail; pytest 63 passed
- Decisions: none new
- Next: tag phase 4, stop for owner

## [2026-10-17 18:54] Phase 4 -- Owner decision D-015: active chain super-120b + gpt-oss-20b, standby m
- What: Owner decision D-015: active chain super-120b + gpt-oss-20b, standby models in config/env; tools default to active
- Files: core/config.py tools/test_models.py tools/compare_models.py acceptance_hooks.py tests/test_llm.py .env.example DECISIONS_LOCAL.md phases/04_llm_access/REPORT.md
- Tests: pytest 66 passed; real: test_models super 200 1.0s OK, gpt-oss 200 1.4s OK; compare 5/5 valid JSON both; real call_llm OK both
- Decisions: D-015
- Next: acceptance phase 4, stop

## [2026-10-17 18:57] Phase 4 -- Owner answers D-011 and P3.M2 logged; model_health thresholds accepted
- What: Owner answers D-011 and P3.M2 logged; model_health thresholds accepted by default; L-003 kept open
- Files: DECISIONS_LOCAL.md OPEN_QUESTIONS_LOCAL.md RESUME.md
- Tests: no code change; pytest and acceptance re-run below
- Decisions: D-016
- Next: STOP for owner: P4.M2, L-003, tag decision

## [2026-10-17 18:57] Phase 4 -- Fix: restore L-001 and L-002 owner answers overwritten by a bulk edit
- What: Fix: restore L-001 and L-002 owner answers overwritten by a bulk edit
- Files: OPEN_QUESTIONS_LOCAL.md
- Tests: none (text only)
- Decisions: none
- Next: STOP for owner

## [2026-10-17 19:02] Phase 4 -- Phase 4 close-out: owner confirmation, D-017 allow-list decision, tag 
- What: Phase 4 close-out: owner confirmation, D-017 allow-list decision, tag plan
- Files: DECISIONS_LOCAL.md OPEN_QUESTIONS_LOCAL.md RESUME.md
- Tests: no code change
- Decisions: D-017
- Next: tag phase 4, STOP

## [2026-10-17 19:06] Phase 4 -- Tag housekeeping: phase-3-done re-created by owner on 6eb2a9b, phase-4
- What: Tag housekeeping: phase-3-done re-created by owner on 6eb2a9b, phase-4-done re-tagged
- Files: DECISIONS_LOCAL.md RESUME.md
- Tests: no code change; tag_phase.sh 4 and acceptance below
- Decisions: D-018
- Next: STOP before phase 5

## [2026-10-17 19:11] Phase 5 -- Site access: fetch_page, real-site guard, auth with capped login, logi
- What: Site access: fetch_page, real-site guard, auth with capped login, login_manual, mock forum
- Files: core/fetch.py core/site_guard.py core/config.py adapters/darkforums/ scripts/login_manual.py scripts/verify_session.py tests/mock_forum/ tests/conftest.py tests/test_fetch_guard.py tests/test_auth.py config/darkforums_selectors.yaml
- Tests: pytest 101 passed (browser tests against the mock)
- Decisions: D-019
- Next: acceptance phase 5

## [2026-10-17 19:23] Phase 5 -- Audit fixes: URL parser-differential bypass (C1), service workers, web
- What: Audit fixes: URL parser-differential bypass (C1), service workers, websockets, session file mode, login_manual limiter/detector
- Files: core/site_guard.py core/fetch.py adapters/darkforums/auth.py scripts/login_manual.py tests/test_fetch_guard.py DECISIONS_LOCAL.md
- Tests: pytest 110 passed
- Decisions: D-020
- Next: acceptance phase 5, proposer, tag

## [2026-10-17 19:23] Phase 5 -- Phase 5 final: acceptance PASS, audit fixed, proposals written
- What: Phase 5 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md
- Tests: run_acceptance --phase 5: 20 pass 0 fail; pytest 110 passed
- Decisions: none new
- Next: tag phase 5, stop for owner

## [2026-10-17 19:32] Phase 6 -- Pre-flight prepared: capture_samples tool (dry-run default, strict blo
- What: Pre-flight prepared: capture_samples tool (dry-run default, strict block stop), sanitizer, mock tests
- Files: tools/capture_samples.py tools/sanitize_html.py core/block_detector.py tests/test_capture.py tests/mock_forum/server.py DECISIONS_LOCAL.md RESUME.md TODO.md
- Tests: pytest 121 passed; dry run printed the plan, no network
- Decisions: D-021
- Next: wait for the owner's go, then acquire site lock and capture

## [2026-10-17 19:36] Phase 6 -- Owner GO for sample capture; sanitizer rewritten to the owner's policy
- What: Owner GO for sample capture; sanitizer rewritten to the owner's policy; fixtures kept untracked
- Files: tools/sanitize_html.py tools/capture_samples.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_capture.py 11 passed
- Decisions: D-022
- Next: acquire site lock, run capture_samples --go, report

## [2026-10-17 19:38] Phase 6 -- Real sample capture executed (5 requests, no block), sanitised fixture
- What: Real sample capture executed (5 requests, no block), sanitised fixtures untracked, report prepared
- Files: tools/capture_samples.py tools/sanitize_html.py DECISIONS_LOCAL.md RESUME.md (fixtures untracked)
- Tests: pytest tests/test_capture.py 11 passed; real capture exit 0; resanitize offline
- Decisions: D-023
- Next: owner reviews fixtures; then parsers

## [2026-10-17 19:45] Phase 6 -- Extra-thread capture mode with persistent request cap
- What: Extra-thread capture mode with persistent request cap
- Files: tools/capture_samples.py tests/test_capture.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_capture.py 12 passed
- Decisions: D-024
- Next: acquire lock, run --go --extra-thread (request 6 of 6)

## [2026-10-17 19:49] Phase 6 -- Parsers (list, thread, dates), dedup with INSERT OR IGNORE + rowcount,
- What: Parsers (list, thread, dates), dedup with INSERT OR IGNORE + rowcount, mock real structure, extra thread captured
- Files: adapters/darkforums/{list_scraper,thread_scraper,dates}.py core/dedup.py core/agent_db.py core/db.py tests/mock_forum/server.py tests/test_scrapers.py tests/fixtures/real_like config/darkforums_selectors.yaml DECISIONS_LOCAL.md
- Tests: pytest 148 passed (old mock tests included)
- Decisions: D-025
- Next: acceptance phase 6

## [2026-10-17 19:54] Phase 6 -- Audit follow-ups: total request budget before every request, stricter 
- What: Audit follow-ups: total request budget before every request, stricter slug sanitising, link retry on duplicates, strict 12h clock
- Files: tools/capture_samples.py tools/sanitize_html.py core/dedup.py adapters/darkforums/dates.py tests/test_capture.py tests/test_scrapers.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_scrapers.py tests/test_capture.py 41 passed
- Decisions: D-026
- Next: full tests, acceptance phase 6, proposer, tag

## [2026-10-17 19:56] Phase 6 -- Phase 6 final: acceptance PASS, audit fixed, proposals written
- What: Phase 6 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md
- Tests: run_acceptance --phase 6: 19 pass 0 fail; pytest 151 passed
- Decisions: none new
- Next: tag phase 6, stop for owner

## [2026-10-17 21:33] Phase 6 -- Phase 6 confirmed by owner; raw HTML purged; fixture check tool; hidde
- What: Phase 6 confirmed by owner; raw HTML purged; fixture check tool; hidden-content option C recorded
- Files: tools/check_fixtures.py DECISIONS_LOCAL.md
- Tests: check_fixtures: 20 threads, 1 post/1 image/2 code blocks, RESULT OK; raw_html empty
- Decisions: D-027
- Next: start phase 7

## [2026-10-17 21:36] Phase 7 -- Backfill: resumable read-only loop, checkpoints, manual-start tool, ho
- What: Backfill: resumable read-only loop, checkpoints, manual-start tool, hook, mock kill/resume test
- Files: core/backfill.py core/checkpoints.py tools/run_backfill.py acceptance_hooks.py tests/test_backfill.py DECISIONS_LOCAL.md phases/07_backfill/NOTES.md
- Tests: pytest 162 passed incl. SIGKILL+resume against the mock
- Decisions: D-028
- Next: acceptance phase 7

## [2026-10-17 21:41] Phase 7 -- Audit follow-ups: consecutive-failure stop, page-1 resume, failed-thre
- What: Audit follow-ups: consecutive-failure stop, page-1 resume, failed-thread retry queue, hard stop on 2nd signal, data-dir flag
- Files: core/backfill.py tools/run_backfill.py tests/test_backfill.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_backfill.py 16 passed
- Decisions: D-029
- Next: full tests, acceptance phase 7, proposer, tag

## [2026-10-17 21:44] Phase 7 -- Phase 7 final: acceptance PASS, audit fixed, proposals written
- What: Phase 7 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md
- Tests: run_acceptance --phase 7: 18 pass 0 fail; pytest 167 passed
- Decisions: none new
- Next: tag phase 7, stop for owner

## [2026-10-17 21:58] Phase 8 -- Phase 7 confirmed; owner correction of decision 15 for backfill leaks 
- What: Phase 7 confirmed; owner correction of decision 15 for backfill leaks logged (D-030)
- Files: DECISIONS_LOCAL.md
- Tests: none (decision only)
- Decisions: D-030
- Next: ask proposer to amend P7-E, then phase 8 step by step

## [2026-10-17 22:08] Phase 8 -- Preliminary analysis, geo labels, watchlist matching, reply filter wit
- What: Preliminary analysis, geo labels, watchlist matching, reply filter with backfill rule, D-017 allow-list
- Files: core/geo.py core/context_signals.py core/watchlist.py core/leak_analyzer.py core/reply_filter.py core/llm_client.py core/config.py core/db.py core/dedup.py core/backfill.py tools/run_analysis.py acceptance_hooks.py tests/test_phase8.py tests/test_llm.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_phase8.py 32 passed; real proxy demo on invented leaks OK
- Decisions: D-031
- Next: full tests + acceptance phase 8

## [2026-10-17 22:11] Phase 8 -- Owner clarification D-032: backfill uses the same reply-filter outcome
- What: Owner clarification D-032: backfill uses the same reply-filter outcome as live; only priority differs
- Files: core/reply_filter.py core/leak_analyzer.py tests/test_phase8.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_phase8.py 32 passed (live vs backfill identical outcomes)
- Decisions: D-032 (supersedes D-030 point 2)
- Next: wait for the auditor, then acceptance, proposer (ask it to correct P7-E resolution), tag

## [2026-10-17 22:17] Phase 8 -- Audit follow-ups: generic Arabic names hint-only, text cap, strict par
- What: Audit follow-ups: generic Arabic names hint-only, text cap, strict parsing, poison-item cap, Arabic clitics, strict sensitive flag
- Files: config/watchlist.yaml core/leak_analyzer.py core/watchlist.py core/llm_client.py tests/test_phase8.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_phase8.py 38 passed; seed 116 rows
- Decisions: D-033
- Next: full tests, acceptance, proposer, tag

## [2026-10-17 22:19] Phase 8 -- Phase 8 final: acceptance PASS, audit fixed, proposals written
- What: Phase 8 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md
- Tests: run_acceptance --phase 8: 21 pass 0 fail; pytest 209 passed
- Decisions: none new
- Next: tag phase 8, stop for owner

## [2026-10-17 22:32] Phase 9 -- Phase 8 confirmed; strong/weak signals (D-034), proxy model check, tes
- What: Phase 8 confirmed; strong/weak signals (D-034), proxy model check, tests
- Files: core/context_signals.py core/watchlist.py core/reply_filter.py core/leak_analyzer.py core/llm_client.py tools/compare_models.py tests/test_phase8.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_phase8.py tests/test_llm.py 69 passed
- Decisions: D-034
- Next: phase 9 build

## [2026-10-17 22:37] Phase 9 -- Reply layer: fail-closed sender, 4 wordings with owner approval, pacin
- What: Reply layer: fail-closed sender, 4 wordings with owner approval, pacing, reveal storage, mock locked threads
- Files: adapters/darkforums/reply.py core/reply_variants.py config/reply_variants.yaml core/config.py core/db.py core/fetch.py adapters/darkforums/selectors.py tools/run_replies.py tools/approve_reply_variants.py tests/mock_forum/server.py tests/test_reply.py tests/test_fetch_guard.py acceptance_hooks.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_reply.py 19 passed (mock server end-to-end incl. 403 on the reply POST)
- Decisions: D-035
- Next: full tests + acceptance phase 9

## [2026-10-17 22:46] Phase 9 -- Audit fixes: structure by leak host, reply claims (no double reply), h
- What: Audit fixes: structure by leak host, reply claims (no double reply), host-bound form, caps incl. failures, size caps, strict approval
- Files: adapters/darkforums/reply.py core/db.py core/reply_variants.py tools/run_replies.py tests/test_reply.py tests/test_db.py DECISIONS_LOCAL.md
- Tests: pytest full run, see below
- Decisions: D-036
- Next: acceptance phase 9, proposer, tag

## [2026-10-17 22:48] Phase 9 -- Phase 9 final: acceptance PASS, audit fixed, proposals written
- What: Phase 9 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md
- Tests: run_acceptance --phase 9: 19 pass 0 fail; pytest 249 passed
- Decisions: none new
- Next: tag phase 9, stop for owner

## [2026-10-17 23:01] Phase 10 -- Phase 9 closed by owner; wordings commit; P9-B conditions; docs update
- What: Phase 9 closed by owner; wordings commit; P9-B conditions; docs updated for 16 tables
- Files: docs/03_DATABASE_SCHEMA.md docs/05_BUILD_SEQUENCE.md GETTING_STARTED.md DECISIONS_LOCAL.md
- Tests: none (docs/decisions only)
- Decisions: D-037
- Next: read phase 10 and start

## [2026-10-17 23:09] Phase 10 -- Full pass on revealed leaks and Palestine pipeline (alert + deep analy
- What: Full pass on revealed leaks and Palestine pipeline (alert + deep analysis), israel_only reclassification
- Files: core/leak_analyzer.py core/palestine_pipeline.py core/db.py tools/run_analysis.py tests/test_phase10.py tests/test_phase8.py DECISIONS_LOCAL.md phases/10_full_analysis_palestine/NOTES.md
- Tests: pytest tests/test_phase10.py 15 passed; real proxy demo on invented leaks OK
- Decisions: D-038
- Next: full tests + acceptance phase 10

## [2026-10-17 23:21] Phase 10 -- Audit follow-ups: prompt window keeps the revealed part, evidence stri
- What: Audit follow-ups: prompt window keeps the revealed part, evidence strictness, alert upgrade, given-up/downgrade flags
- Files: core/leak_analyzer.py core/palestine_pipeline.py tests/test_phase10.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_phase10.py tests/test_phase8.py 74 passed
- Decisions: D-039
- Next: full tests, acceptance, proposer, tag

## [2026-10-17 23:38] Phase 10 -- Phase 10 final after restart: state verified from files, acceptance PA
- What: Phase 10 final after restart: state verified from files, acceptance PASS, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md
- Tests: git clean at 9c1dbe2; pytest 273 passed; run_acceptance --phase 10: 17 pass 0 fail
- Decisions: none new
- Next: tag phase 10, stop for owner

## [2026-10-18 00:13] Phase 11 -- Dashboard on 127.0.0.1:8090 (read-only, offline, escaped) with alert r
- What: Dashboard on 127.0.0.1:8090 (read-only, offline, escaped) with alert review states
- Files: dashboard/ core/alert_states.py core/db.py tools/run_dashboard.py tests/test_dashboard.py DECISIONS_LOCAL.md phases/11_dashboard/NOTES.md
- Tests: pytest tests/test_dashboard.py 23 passed (real server, injection payloads)
- Decisions: D-040
- Next: full tests + acceptance phase 11

## [2026-10-18 00:33] Phase 11 -- Audit follow-ups: urgent view speed, page clamp, csrf/origin hardening
- What: Audit follow-ups: urgent view speed, page clamp, csrf/origin hardening, timestamp tolerance, NUL stripping
- Files: core/db.py dashboard/app.py adapters/darkforums/reply.py tests/test_dashboard.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_dashboard.py 28 tests, see full run
- Decisions: D-041
- Next: full tests, acceptance, proposer, tag

## [2026-10-18 00:37] Phase 11 -- Phase 11 final: acceptance PASS, audit fixed, proposals written
- What: Phase 11 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md
- Tests: run_acceptance --phase 11: 18 pass 0 fail; pytest 301 passed
- Decisions: none new
- Next: tag phase 11, stop for owner

## [2026-10-18 00:54] Phase 11 -- Bug fix: older database gave 500 on the dashboard; safe migration, cle
- What: Bug fix: older database gave 500 on the dashboard; safe migration, clear migration page, demo database, tests on real old schemas
- Files: core/db.py dashboard/app.py dashboard/templates/migrate.html tools/migrate_db.py tools/make_demo_db.py tools/run_dashboard.py tools/run_analysis.py tools/run_replies.py tools/run_backfill.py tests/test_migration.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_migration.py 15 passed
- Decisions: D-042
- Next: full tests, acceptance phase 11 again

## [2026-10-18 00:59] Phase 11 -- Acceptance re-run after the old-database fix
- What: Acceptance re-run after the old-database fix
- Files: core/db.py RESUME.md
- Tests: run_acceptance --phase 11: 18 pass 0 fail; pytest 316 passed
- Decisions: none
- Next: stop for owner

## [2026-10-18 03:34] Phase 11 -- Phase 11 confirmed; gitignore for backups/demo; run_dashboard accepts 
- What: Phase 11 confirmed; gitignore for backups/demo; run_dashboard accepts a folder; demo statuses now produced by decide()
- Files: .gitignore tools/run_dashboard.py tools/make_demo_db.py tests/test_migration.py DECISIONS_LOCAL.md RESUME.md
- Tests: pytest tests/test_migration.py 18 passed
- Decisions: D-043
- Next: owner deletes the old tag; then tag_phase.sh 11; wait for go to phase 12

## [2026-10-18 04:46] Phase 12 -- Live Monitor, scheduler, hard read budget, run_monitor tool, dashboard
- What: Live Monitor, scheduler, hard read budget, run_monitor tool, dashboard monitor page, Arabic runbook
- Files: core/live_monitor.py core/scheduler.py core/monitor_cycle.py core/request_budget.py core/rate_limiter.py core/backfill.py core/config.py adapters/darkforums/reply.py tools/run_monitor.py tools/run_live.sh tools/run_backfill.sh tools/run_dashboard.sh dashboard/ tests/test_monitor.py tests/test_dashboard.py tests/mock_forum/server.py RUNBOOK_AR.md DECISIONS_LOCAL.md acceptance_hooks.py
- Tests: pytest tests/test_monitor.py 33 passed incl. kill -9, long-gap restart, double start, flags, 403; tests/test_dashboard.py 30 passed
- Decisions: D-044
- Next: full tests + acceptance phase 12

## [2026-10-18 05:08] Phase 12 -- Audit follow-ups: gap frontier (hole after long downtime), stop/budget
- What: Audit follow-ups: gap frontier (hole after long downtime), stop/budget exceptions, clock jumps, garbage state, lock inode check, kill-flag checks inside every request
- Files: core/live_monitor.py core/scheduler.py core/backfill.py core/request_budget.py core/block_detector.py core/fetch.py adapters/darkforums/auth.py adapters/darkforums/reply.py dashboard/app.py tools/run_monitor.py tests/test_monitor.py tests/test_dashboard.py DECISIONS_LOCAL.md
- Tests: pytest tests/test_monitor.py tests/test_dashboard.py 88 passed
- Decisions: D-045
- Next: full tests, acceptance, proposer, tag

## [2026-10-18 05:15] Phase 12 -- Phase 12 final: acceptance PASS, audit fixed, proposals written
- What: Phase 12 final: acceptance PASS, audit fixed, proposals written
- Files: RESUME.md TODO.md PROPOSALS.md tests/test_fetch_guard.py
- Tests: run_acceptance --phase 12: 18 pass 0 fail; pytest all green (monitor 49 incl. process tests)
- Decisions: none new
- Next: tag phase 12, stop for owner

## [2026-10-18 05:42] Phase 12 -- Manual-check follow-ups: netguard + temp data dir, real-host counter, 
- What: Manual-check follow-ups: netguard + temp data dir, real-host counter, dynamic page count/ETA/top-walk, --pilot cap, preflight tool, demo_monitor.sh
- Files: core/*.py tools/run_monitor.py tools/preflight_window.py tools/demo_monitor.* tests/test_pilot.py tests/test_preflight.py tests/test_demo_monitor.py tests/test_netguard.py RUNBOOK_AR.md DECISIONS_LOCAL.md
- Tests: pytest all: 397 passed
- Decisions: D-046
- Next: acceptance phase 12, report to owner, wait

## [2026-10-18 05:59] Phase 12 -- Acceptance fix: no secret-like literal in test_netguard
- What: Acceptance fix: no secret-like literal in test_netguard
- Files: tests/test_netguard.py
- Tests: acceptance phase 12: 17 pass 0 fail (G15 warn = this commit); pytest 397
- Decisions: none
- Next: report to owner and wait

## [2026-10-18 07:15] Phase 12 -- Hardening step 0: clone reproducibility; K2 test made hermetic
- What: Hardening step 0: clone reproducibility; K2 test made hermetic
- Files: tests/test_monitor.py ../supervisor/HARDENING/00_clone_reproducibility.md
- Tests: clean workspace pytest 396 pass; acceptance 17/0
- Decisions: none
- Next: L6 safety invariants

## [2026-10-18 07:30] Phase 12 -- Hardening lens L6: 3 HIGH fixed (WebRTC, gate=forum host only, reply h
- What: Hardening lens L6: 3 HIGH fixed (WebRTC, gate=forum host only, reply host check)
- Files: core/site_guard.py core/fetch.py adapters/darkforums/reply.py tests/test_hardening_l6.py tests/test_reply.py tests/test_fetch_guard.py ../supervisor/HARDENING/
- Tests: pytest 401 passed
- Decisions: D-047
- Next: lens L2 pentest

## [2026-10-18 07:51] Phase 12 -- Hardening lens L2 pentest: 4 HIGH fixed (linear block detector, poster
- What: Hardening lens L2 pentest: 4 HIGH fixed (linear block detector, poster cannot trigger block, hostile list rows skipped, injection floor)
- Files: core/block_detector.py adapters/darkforums/list_scraper.py core/leak_analyzer.py tests/test_hardening_l2.py tests/test_phase8.py ../supervisor/HARDENING/
- Tests: pytest 436 passed
- Decisions: D-048
- Next: lens L1 logic/flow

## [2026-10-18 08:03] Phase 12 -- Hardening lens L1 logic/flow: 3 HIGH fixed (row identity, pilot cap fr
- What: Hardening lens L1 logic/flow: 3 HIGH fixed (row identity, pilot cap from DB, reply-without-reveal)
- Files: core/live_monitor.py core/backfill.py core/monitor_cycle.py tools/run_monitor.py adapters/darkforums/reply.py tests/test_hardening_l1.py ../supervisor/HARDENING/
- Tests: pytest 441 passed
- Decisions: D-049
- Next: lens L3 mutation testing

## [2026-10-18 13:16] Phase 12 -- Hardening lens L3 mutation testing: 296 mutants, 115 new tests, 3 smal
- What: Hardening lens L3 mutation testing: 296 mutants, 115 new tests, 3 small fixes
- Files: tests/test_hardening_l3_*.py dashboard/server.py tools/run_backfill.py tools/run_replies.py core/config.py ../supervisor/HARDENING/
- Tests: pytest 560 passed
- Decisions: D-050
- Next: lens L4 SRE fault injection

## [2026-10-18 14:17] Phase 12 -- Hardening lens L4 SRE: 6 HIGH fixed (pending after kill, lost links, p
- What: Hardening lens L4 SRE: 6 HIGH fixed (pending after kill, lost links, poison leak, scheduler state writes, deep retry cap, limiter clock step)
- Files: core/dedup.py core/leak_analyzer.py core/live_monitor.py core/llm_client.py core/palestine_pipeline.py core/rate_limiter.py core/scheduler.py tests/test_hardening_l4.py ../supervisor/HARDENING/
- Tests: pytest 568 passed
- Decisions: D-051
- Next: lens L5 scale/chaos

## [2026-10-18 15:18] Phase 12 -- Hardening lens L5 scale/chaos fixes + tests; full suite once
- What: Hardening lens L5 scale/chaos fixes + tests; full suite once
- Files: core/fetch.py core/live_monitor.py dashboard/ tools/run_backfill.py adapters/darkforums/reply.py tests/test_hardening_l5.py ../supervisor/HARDENING/
- Tests: pytest 577 passed
- Decisions: D-052
- Next: acceptance phase 12, Arabic summary

## [2026-10-18 15:53] Phase 12 -- Hardening round 2 (a-f): LLM text controls, protected ports, flags in 
- What: Hardening round 2 (a-f): LLM text controls, protected ports, flags in batches, size cap, LLM deadline, monitor.log, cookie text
- Files: core/llm_client.py core/site_guard.py core/fetch.py core/leak_analyzer.py core/palestine_pipeline.py core/scheduler.py core/config.py tools/ tests/test_hardening_r2*.py DECISIONS_LOCAL.md
- Tests: pytest full: 613 passed after one fake fix
- Decisions: D-053
- Next: one auditor on changed files

## [2026-10-18 16:20] Phase 12 -- Hardening round 2 audit follow-ups: chunked size cap, INTERRUPT reset
- What: Hardening round 2 audit follow-ups: chunked size cap, INTERRUPT reset
- Files: core/fetch.py tools/run_monitor.py tests/test_hardening_r2d.py tests/test_hardening_l3_fetch_sched.py
- Tests: pytest 614 passed
- Decisions: D-053
- Next: owner decision

## [2026-10-18 18:56] Phase 13 -- Steps 1-3: backup tool (restore tested), agent interpreter decision D-
- What: Steps 1-3: backup tool (restore tested), agent interpreter decision D-054, login cap global
- Files: tools/backup_db.py adapters/darkforums/auth.py core/request_budget.py scripts/login_manual.py requirements.txt tests/test_backup.py tests/test_login_cap.py
- Tests: pytest targeted: 6 + 4 passed
- Decisions: D-054
- Next: step 4

## [2026-10-18 18:56] Phase 13 -- Steps 4-5: image caps 3/9 + image_analysis_log.jsonl; agents only as t
- What: Steps 4-5: image caps 3/9 + image_analysis_log.jsonl; agents only as tools/worker.py subprocesses (clean env, alerts, consumer rules)
- Files: core/image_fetch.py core/agent_runner.py core/agent_results.py core/agent_db.py tools/run_agents.py core/fetch.py acceptance_hooks.py tests/test_image_fetch.py tests/test_agent_runner.py
- Tests: pytest targeted: 7 + 9 passed; offline worker smoke on synthetic rows OK
- Decisions: D-055
- Next: step 6

## [2026-10-18 18:56] Phase 13 -- Steps 6-8: signed gate/reply flags + open_pilot_gate.py + PILOT_DONE f
- What: Steps 6-8: signed gate/reply flags + open_pilot_gate.py + PILOT_DONE from code; Discord policy; reply preflight, no 307 replay, exact reply form, atomic caps, stop after 3 failures
- Files: core/site_guard.py core/config.py tools/open_pilot_gate.py core/palestine_notify.py tools/preflight_reply.py adapters/darkforums/reply.py core/fetch.py tests/test_pilot_gate.py tests/test_discord_policy.py tests/test_step8.py
- Tests: full suite: 681 passed
- Decisions: D-055 D-056 D-057
- Next: acceptance phase 13

## [2026-10-18 19:22] Phase 13 -- Phase 13 final: auditor follow-ups D-058, proposer P13-A..E, full suit
- What: Phase 13 final: auditor follow-ups D-058, proposer P13-A..E, full suite 687 passed
- Files: scripts/login_manual.py core/site_guard.py tools/open_pilot_gate.py core/agent_runner.py tools/run_agents.py core/palestine_notify.py adapters/darkforums/auth.py PROPOSALS.md
- Tests: pytest 687 passed; acceptance phase 13 22/22 (before follow-ups)
- Decisions: D-058
- Next: tag_phase.sh 13, STOP

## [2026-10-19 14:29] Phase 13 -- Post-phase: ImageAgent e2e on synthetic images (fixes: route label, re
- What: Post-phase: ImageAgent e2e on synthetic images (fixes: route label, real-image refusal, numpy)
- Files: tools/image_agent_e2e.py core/agent_runner.py core/image_fetch.py requirements.txt tests/test_agent_runner.py tests/test_image_fetch.py ../supervisor/IMAGE_AGENT_E2E.md
- Tests: targeted: 19 passed; e2e fake x3 + real x2
- Decisions: none
- Next: owner: Part 2 LinkAgent

## [2026-10-22 05:38] Phase 13 -- Image reading redesign (D-059): stage 1 patch (applied by owner), 8082
- What: Image reading redesign (D-059): stage 1 patch (applied by owner), 8082 config, vision probe, stage 2 post-worker layer, stage 3 e2e v2
- Files: core/image_results.py core/image_fetch.py core/agent_runner.py core/config.py core/site_guard.py core/db.py tools/probe_vision_models.py tools/image_agent_e2e2.py tools/run_agents.py agent_patches/ tests/test_image_results.py tests/test_probe_vision.py
- Tests: full suite 710 passed
- Decisions: D-059 addendum
- Next: acceptance phase 13, owner: patch 2 + D-060

## [2026-10-22 07:07] Phase 13 -- Phase I image agent (D-060): patch 3, refusal tool, aggressive tests, 
- What: Phase I image agent (D-060): patch 3, refusal tool, aggressive tests, auditor fixes
- Files: core/agent_runner.py core/image_results.py core/image_fetch.py core/config.py tools/vision_refusal_test.py tests/test_image_aggressive.py
- Tests: 763 passed; acceptance 13 PASS
- Decisions: audit H1/M1-M4 fixed; 8082 hung so model rates unverified
- Next: Phase II LinkAgent e2e

## [2026-10-22 07:23] Phase 13 -- Phases II+III: LinkAgent e2e, D-061, gate expiry, run_pilot.py, audito
- What: Phases II+III: LinkAgent e2e, D-061, gate expiry, run_pilot.py, auditor fixes
- Files: tools/link_agent_e2e.py tools/run_pilot.py core/site_guard.py tools/open_pilot_gate.py
- Tests: 786 passed; acceptance 13 PASS
- Decisions: D-061
- Next: final report

## [2026-10-23 16:11] Phase 13 -- D-069 login path after guard tightening: fix auth.login + login_manual
- What: D-069 login path after guard tightening: fix auth.login + login_manual, 12 tests
- Files: adapters/darkforums/auth.py scripts/login_manual.py tests/test_login_after_guard.py DECISIONS_LOCAL.md
- Tests: tests/test_login_after_guard.py 12 passed; with auth/login_manual fixes removed 5 resp. 1 fail; related suites 73 passed
- Decisions: D-069
- Next: open_pilot_gate dry run, then phase 14 prep docs

## [2026-10-23 16:22] Phase 14 -- D-070 phase 14 prep: EVALUATION_PLAN.md (Arabic) + tools/evaluate.py (
- What: D-070 phase 14 prep: EVALUATION_PLAN.md (Arabic) + tools/evaluate.py (read-only, copy of DB) + 7 tests
- Files: docs/EVALUATION_PLAN.md tools/evaluate.py tests/test_evaluate.py DECISIONS_LOCAL.md
- Tests: tests/test_evaluate.py 7 passed; run on the synthetic evidence DB prints SYNTHETIC banner
- Decisions: D-070 (phase 14 NOT started: preparation only, owner confirmation pending)
- Next: docs/TESTING_EVIDENCE.md, PROFESSOR_UPDATE_NOTES.md

## [2026-10-23 16:49] Phase 13 -- Owner-away order finished: D-069 login fix, D-070 evaluation prep, D-0
- What: Owner-away order finished: D-069 login fix, D-070 evaluation prep, D-071 evidence index + professor notes; final gates
- Files: docs/TESTING_EVIDENCE.md docs/PROFESSOR_UPDATE_NOTES.md docs/EVALUATION_PLAN.md tools/make_evidence.sh tools/evaluate.py RESUME.md
- Tests: full suite 922 passed in 435.90s; acceptance --upto 13 80/80; --phase 13 22/22; make_evidence.sh ALL CHECKS PASS; gate dry run all [OK]
- Decisions: D-069 D-070 D-071
- Next: STOP: owner reviews (Arabic report)

## [2026-10-24 00:34] Phase 13 -- D-072..D-076 after the first pilot forensics: resource_type in ledger,
- What: D-072..D-076 after the first pilot forensics: resource_type in ledger, doc/sub-resource counting + tripwires, blocked types test, interrupted model calls + interrupted leaks, F2 rejected, wording
- Files: core/fetch.py core/site_guard.py core/request_budget.py core/config.py core/model_ledger.py core/llm_client.py core/leak_analyzer.py tools/preflight_window.py tools/run_monitor.py tools/run_pilot.py tools/pilot_workflow_e2e.py docs/PILOT_CHECKLIST.md tests/test_resource_accounting.py tests/test_interrupted_stop.py evidence/pilot_forensics_2026-10-24.md
- Tests: new tests 16 + 5 pass; pilot_workflow_e2e 3 passed after making its real-data check relative; full suite next
- Decisions: D-072 D-073 D-074 D-075(F2 rejected) D-076
- Next: full suite once, acceptance --upto 13 and --phase 13, STOP

## [2026-10-24 01:41] Phase 13 -- final gates after D-072..D-076
- What: final gates after D-072..D-076
- Files: docs/TESTING_EVIDENCE.md RESUME.md
- Tests: suite 943 passed twice (774 s, 802 s); acceptance --upto 13 80/80; --phase 13 21/22 (G14: one unidentified flaky failure, then a 900 s timeout under CPU load from non-DarkWatch processes)
- Decisions: none
- Next: owner reruns --phase 13 on an idle machine

## [2026-10-24 01:46] Phase 13 -- D-077..D-079: hidden-content placeholder (text), Monitor wording, 0600
- What: D-077..D-079: hidden-content placeholder (text), Monitor wording, 0600 database files, PILOT_RESULT.md
- Files: core/hidden_placeholder.py core/leak_analyzer.py core/db.py core/site_guard.py dashboard/ tools/reevaluate_hidden.py tools/backup_db.py tools/preflight_window.py docs/PILOT_RESULT.md tests/test_hidden_and_perms.py
- Tests: tests/test_hidden_and_perms.py 26 passed; full suite next
- Decisions: D-077 D-078 D-079
- Next: full suite once, acceptance --upto 13 and --phase 13, STOP

## [2026-10-24 02:18] Phase 13 -- final gates after D-077..D-079
- What: final gates after D-077..D-079
- Files: docs/TESTING_EVIDENCE.md RESUME.md tests/
- Tests: suite 969 passed in 454 s; acceptance --upto 13 80/80; --phase 13 22/22
- Decisions: none
- Next: STOP, owner

## [2026-10-24 02:34] Phase 13 -- D-080 live cycle writes scrape_runs (running, completed/failed/halted_
- What: D-080 live cycle writes scrape_runs (running, completed/failed/halted_block, stale rows closed at start), run_id on new live leaks
- Files: core/live_monitor.py core/scheduler.py docs/03_DATABASE_SCHEMA.md tests/test_scrape_runs_live.py tests/test_monitor.py DECISIONS_LOCAL.md
- Tests: tests/test_scrape_runs_live.py 5 + tests/test_monitor.py all pass
- Decisions: D-080
- Next: part B: hidden-only leaks analysed by the model on the visible part

## [2026-10-24 02:38] Phase 13 -- D-081 hidden-only leaks analysed by the model on the visible part (PAR
- What: D-081 hidden-only leaks analysed by the model on the visible part (PARTIAL marker, labelled alert, dashboard badges), reevaluate_hidden --use-model
- Files: core/hidden_placeholder.py core/leak_analyzer.py core/palestine_pipeline.py dashboard/ tools/reevaluate_hidden.py tests/test_hidden_partial.py tests/test_hidden_and_perms.py
- Tests: tests/test_hidden_partial.py 13 passed; related suites 148 passed
- Decisions: D-081
- Next: backup, the single real run on leak 3, full suite, acceptance

## [2026-10-24 03:03] Phase 13 -- final gates after D-080/D-081
- What: final gates after D-080/D-081
- Files: docs/TESTING_EVIDENCE.md RESUME.md
- Tests: suite 986 passed in 445.79 s; acceptance --upto 13 80/80; --phase 13 22/22; the single real run on leak 3: 2 HTTP calls (429 then ultra 200)
- Decisions: none
- Next: STOP, owner

## [2026-10-24 03:28] Phase 13 -- D-082..D-085: partial analyses without certainty, supervised session r
- What: D-082..D-085: partial analyses without certainty, supervised session runner + session gate, watchdog, AUTO_RELOGIN_PROPOSAL, SESSION_CHECKLIST
- Files: core/site_guard.py core/scheduler.py core/live_monitor.py core/monitor_cycle.py core/rate_limiter.py core/config.py core/leak_analyzer.py core/hidden_placeholder.py tools/run_session.py tools/watchdog.py tools/run_monitor.py tools/open_pilot_gate.py tools/preflight_window.py docs/ tests/test_session.py tests/test_watchdog.py tests/test_hidden_partial.py
- Tests: tests/test_session.py + tests/test_watchdog.py 24 passed; full suite next
- Decisions: D-082 D-083 D-084 D-085
- Next: full suite, acceptance --upto 13 and --phase 13, STOP

## [2026-10-24 04:04] Phase 13 -- final gates after D-082..D-085
- What: final gates after D-082..D-085
- Files: docs/TESTING_EVIDENCE.md RESUME.md tests/
- Tests: suite 1015 passed in 448.19 s; acceptance --upto 13 80/80; --phase 13 22/22
- Decisions: none
- Next: STOP, owner

## [2026-10-24 05:13] Phase 13 -- D-086..D-088: re-login B+C, session isolation, audit triage
- What: D-086..D-088: re-login B+C, session isolation, audit triage
- Files: core/relogin.py core/site_guard.py core/fetch.py core/scheduler.py tools/run_monitor.py tools/open_pilot_gate.py docs/ tests/
- Tests: suite 1064 passed in 499.32 s; acceptance --upto 13 80/80; --phase 13 22/22; auditor 0 CRIT/1 HIGH fixed/4 MED/10 LOW
- Decisions: D-086 D-087 D-088
- Next: STOP, owner

## [2026-10-24 11:55] Phase 13 -- D-089..D-091: partial-leak rule, preflight session check, real-Chromiu
- What: D-089..D-091: partial-leak rule, preflight session check, real-Chromium test + redirect bypass fix, audit triage
- Files: core/fetch.py core/leak_analyzer.py core/countries.py core/relogin.py tools/preflight_window.py tools/reevaluate_hidden.py docs/ tests/
- Tests: suite 1112 passed in 502.73 s (REQUIRE_CHROMIUM=1, no skips); acceptance --upto 13 and --phase 13 see below
- Decisions: D-089 D-090 D-091
- Next: STOP, owner

## [2026-10-24 13:47] Phase 13 -- D-092/D-093: first-session evidence, category proposal, partial-rule d
- What: D-092/D-093: first-session evidence, category proposal, partial-rule dry run, --watch + audit
- Files: core/live_monitor.py core/monitor_cycle.py core/categories.py tools/run_session.py tools/run_monitor.py tools/normalize_categories.py docs/ evidence/ tests/
- Tests: suite 1151 passed in 579.55 s (REQUIRE_CHROMIUM=1); acceptance --upto 13 80/80; --phase 13 22/22; auditor 0 CRIT/0 HIGH/2 MED/4 LOW
- Decisions: D-092 D-093
- Next: STOP, owner

## [2026-10-24 15:31] Phase 13 -- D-094..D-096: review batch A-F, watch test gaps, bumped-threads propos
- What: D-094..D-096: review batch A-F, watch test gaps, bumped-threads proposal, audit triage, /tmp cleanup
- Files: core/urltext.py core/pii_mask.py core/categories.py core/leak_analyzer.py core/model_health.py core/llm_client.py core/scheduler.py dashboard/ tools/ docs/ evidence/ tests/
- Tests: suite 1204 passed in 534.50 s (REQUIRE_CHROMIUM=1); acceptance --upto 13 80/80; --phase 13 22/22; auditor 0 CRIT/1 HIGH fixed/3 MED fixed/5 LOW
- Decisions: D-094 D-095 D-096
- Next: STOP, owner

## [2026-10-24 19:41] Phase 13 -- D-099 audit fixes: tid guard retry+floor, pii_mask hardening (linear t
- What: D-099 audit fixes: tid guard retry+floor, pii_mask hardening (linear time, SQL/JSON/ws passwords, headers, dob), safe_urljoin, export formula guard, auditor reports saved
- Files: core/pii_mask.py core/live_monitor.py core/monitor_cycle.py core/urltext.py adapters/darkforums/*.py tools/export_leaks.py dashboard/templates/leak.html tests/ evidence/auditor_reports_2026-10-24/
- Tests: full suite 1265 passed + 2 fakes fixed (17 pass); acceptance upto13 79/80, phase13 21/22 (G15 only)
- Decisions: D-099
- Next: owner answers 3 questions; STOP

## [2026-10-25 00:35] Phase 13 -- owner order 2026-10-25: retry-read-cap tests, run_session --watch pre-
- What: owner order 2026-10-25: retry-read-cap tests, run_session --watch pre-run plan (--plan, typed confirmation, --yes), SESSION_CHECKLIST section E
- Files: tests/test_watch.py tests/test_session.py tools/run_session.py docs/SESSION_CHECKLIST.md
- Tests: test_watch+test_session 57 passed
- Decisions: D-100 pending auditor
- Next: auditor (D-087) on checklist/plan, then full suite + acceptance

## [2026-10-25 00:57] Phase 13 -- D-100 auditor fixes, suite 1276
- What: D-100 auditor fixes, suite 1276
- Files: tools/run_session.py docs/SESSION_CHECKLIST.md tests/ DECISIONS_LOCAL.md evidence/auditor_reports_2026-10-24/08*
- Tests: suite 1276 passed
- Decisions: D-100
- Next: acceptance gates; STOP

## [2026-10-25 01:48] Phase 13 -- D-101 typed confirmation for every real session, real-host interval fl
- What: D-101 typed confirmation for every real session, real-host interval floor 1200 s, checklist W1-W7 rewritten
- Files: tools/run_session.py tools/run_monitor.py core/config.py tests/test_session.py docs/SESSION_CHECKLIST.md DECISIONS_LOCAL.md
- Tests: test_session+test_watch+test_monitor 112 passed
- Decisions: D-101
- Next: auditor, full suite, acceptance

## [2026-10-25 01:53] Phase 13 -- D-101 audit fixes + report saved
- What: D-101 audit fixes + report saved
- Files: tools/ tests/test_session.py docs/SESSION_CHECKLIST.md evidence/auditor_reports_2026-10-24/09*
- Tests: session tests pass
- Decisions: D-101
- Next: final gate

## [2026-10-25 06:25] Phase 13 -- D-102 audit fixes, RESUME corrected (push state)
- What: D-102 audit fixes, RESUME corrected (push state)
- Files: core/session_launch.py tools/run_session.py tests/test_session.py docs/DUPLICATE_TITLE_PROPOSAL.md DECISIONS_LOCAL.md RESUME.md
- Tests: session tests 14 passed
- Decisions: D-102
- Next: final gate

## [2026-10-25 18:45] Phase 13 -- D-103 audit fixes + report saved
- What: D-103 audit fixes + report saved
- Files: core/live_monitor.py core/monitor_cycle.py tools/run_session.py tools/rotate_gate_key.py docs/GATE_KEY_ROTATION.md tests/ DECISIONS_LOCAL.md RESUME.md evidence/auditor_reports_2026-10-24/11*
- Tests: catchup+rotate+session+watch tests 99 passed
- Decisions: D-103
- Next: final gate

## [2026-10-25 20:20] Phase 13 -- D-104 audit fixes + report saved
- What: D-104 audit fixes + report saved
- Files: adapters/darkforums/dates.py core/live_monitor.py core/monitor_cycle.py tests/test_forum_dates_real_formats.py DECISIONS_LOCAL.md RESUME.md evidence/
- Tests: date/catchup/scrapers tests 80 passed
- Decisions: D-104
- Next: final gate

## [2026-10-26 01:10] Phase 13 -- D-105 audit fixes + report saved
- What: D-105 audit fixes + report saved
- Files: core/live_monitor.py core/monitor_cycle.py tools/run_session.py tests/test_watch_catchup.py DECISIONS_LOCAL.md RESUME.md evidence/
- Tests: catchup/watch/session/dates tests 123+ passed
- Decisions: D-105
- Next: final gate

## [2026-10-26 02:59] Phase 13 -- Block stop analysis (no code change): evidence/block_stop_2026-10-26.m
- What: Block stop analysis (no code change): evidence/block_stop_2026-10-26.md, D-106
- Files: evidence/block_stop_2026-10-26.md DECISIONS_LOCAL.md RESUME.md
- Tests: no code changed, no tests run (owner: only if code changes)
- Decisions: D-106
- Next: owner decides fixes and the flag

## [2026-10-26 03:39] Phase 13 -- D-107 audit fixes + report saved
- What: D-107 audit fixes + report saved
- Files: core/block_detector.py core/discord_notify.py core/live_monitor.py tools/run_session.py tests/ docs/SESSION_CHECKLIST.md DECISIONS_LOCAL.md RESUME.md evidence/
- Tests: block/analysis/watch/session/safety tests 163 passed
- Decisions: D-107
- Next: final gate

## [2026-10-26 05:06] Phase 13 -- D-109 audit fixes + report saved
- What: D-109 audit fixes + report saved
- Files: core/ tests/ docs/ DECISIONS_LOCAL.md RESUME.md evidence/
- Tests: priority/analysis/watch/session tests passed
- Decisions: D-109
- Next: final gate

## [2026-10-26 06:02] Phase 13 -- D-110 audit fixes + report saved
- What: D-110 audit fixes + report saved
- Files: core/palestine_notify.py dashboard/ tests/ DECISIONS_LOCAL.md evidence/
- Tests: discord/dashboard/analysis/priority tests 97 passed
- Decisions: D-110
- Next: final gate

## [2026-10-26 15:18] Phase 13 -- D-111 Urgent/Alerts columns, checklist lines
- What: D-111 Urgent/Alerts columns, checklist lines
- Files: dashboard/ tests/test_dashboard_country.py docs/SESSION_CHECKLIST.md DECISIONS_LOCAL.md RESUME.md
- Tests: dashboard tests 48 passed
- Decisions: D-111
- Next: final gate

## [2026-10-26 18:16] Phase 13 -- D-112 HTTP error evidence, 5xx rules, session check, summary
- What: D-112 HTTP error evidence, 5xx rules, session check, summary
- Files: core/block_detector.py core/fetch.py core/scheduler.py adapters/darkforums/auth.py tools/run_session.py tests/ docs/ evidence/session_503_2026-10-26.md
- Tests: http/monitor/session/block tests pass
- Decisions: D-112
- Next: auditor, then gates

## [2026-10-26 18:26] Phase 13 -- D-112 audit fixes + report saved
- What: D-112 audit fixes + report saved
- Files: core/ tools/ tests/ DECISIONS_LOCAL.md evidence/
- Tests: http/monitor/session tests pass
- Decisions: D-112
- Next: final gate

## [2026-10-26 21:23] Phase 13 -- D-113 site_maintenance classification, evidence and decision
- What: D-113 site_maintenance classification, evidence and decision
- Files: core/block_detector.py core/live_monitor.py core/scheduler.py core/monitor_cycle.py tools/run_session.py tests/ docs/ evidence/session_503_2026-10-26.md
- Tests: maintenance/http/block/session tests pass
- Decisions: D-113
- Next: auditor, then gates

## [2026-10-26 21:32] Phase 13 -- D-113 audit fixes M1/M2/M3 + tests
- What: D-113 audit fixes M1/M2/M3 + tests
- Files: core/block_detector.py adapters/darkforums/auth.py tests/test_site_maintenance.py evidence/*
- Tests: 69 related tests passed; full gate pending
- Decisions: D-113 follow-up
- Next: full suite + both gates, then STOP

## [2026-10-30 05:18] Phase 13 -- D-114 dev window + safe_push + audit fixes, D-115 design note
- What: D-114 dev window + safe_push + audit fixes, D-115 design note
- Files: core/site_guard.py core/code_hash.py tools/open_dev_window.py tools/dev_probe.py tools/safe_push.py tests/ docs/THIRD_PARTY_FETCH_DESIGN.md evidence/
- Tests: 74 related tests passed; full gate pending
- Decisions: D-114
- Next: gates, push
