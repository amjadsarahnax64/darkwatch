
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

## Phase 3 proposals (safety layer) -- proposer, 2026-10-17

P3-A. Real-HTML regression corpus for the block detector (before phase 5 wires fetch_page)
- What: after the phase 6 sample capture, add the cleaned real pages (list, thread, login) as "must NOT trip" fixtures to tests/test_safety.py; add synthetic "must trip" fixtures for Cloudflare 503 "Just a moment", DDoS-Guard, Error 1020, image CAPTCHA, "Too many requests".
- Why: D-011 patterns are tuned on invented HTML; the real login page may load a captcha script (D-011 item 5 would then halt the system on every login). Better to learn this offline than during the pilot.
- Cost: ~1 hour, fixtures + 10 test lines. Risk: low. Conflicts: none (owner decision 12 allows the capture; fixtures are sanitized).

P3-B. Single mandatory fetch path with a test that proves it
- What: in phase 5, route every request (GET, login POST, reply POST, image fetch, redirects) through one function that does guard_startup, wait_turn, loopback/PILOT_GATE check, then block_detector.inspect; add a test that greps the source for any direct requests/httpx/urllib call outside that module.
- Why: audit CONCERN-3: the safety layer has no production caller yet; one bypassing call defeats rate limiting and block detection.
- Cost: ~40 lines. Risk: low. Conflicts: none (matches CLAUDE.md fetch_page rule).

P3-C. Shared block state across processes
- What: persist the 403/429 window in data/rate_limiter.db (second table) or a small file so Backfill, Live Monitor and reply workers share one streak; also store last request kind so read-after-reply is spaced by the reply delay.
- Why: D-011 leaves the streak per process (3 processes could each see 2 of 403 and never trip) and the limiter spaces a read after a reply by only 2-5 s. Both reduce caution, which the owner rules say to avoid.
- Cost: ~50 lines + concurrent test. Risk: low-medium (must keep BEGIN EXCLUSIVE short). Conflicts: P3.3 says one row, id=1 CHECK for the limiter table; add a separate table, do not alter that one. Needs owner OK since D-011 deferred it.

P3-D. Owner confirmation of D-011 additions and Discord drill
- What: ask the owner to approve the added rules (5-of-10 window, Cloudflare/DDoS-Guard phrases, captcha script on login = block) and to run tools for the webhook test (P3.M1); also add an end-to-end test of a "BLOCKED.flag present -> every entry point (backfill, live, reply, dashboard worker launcher) refuses" for each future entry point as they appear.
- Why: D-011 says "owner may change"; P3.M1 is still pending. Also a flag-removal procedure (who deletes it and what to check first) should be written in TROUBLESHOOTING-style docs for the owner.
- Cost: owner time 5 min; doc 10 lines. Risk: none. Conflicts: none.

P3-E. Time source and clock-safety for the limiter
- What: use time.monotonic only where cross-process is not needed, but keep wall-clock in the DB with a clamp: if last_request_at is in the future by more than max delay (clock jump, WSL resume), treat it as now. Add a test with a future timestamp.
- Why: WSL2 clocks jump after sleep; a future timestamp would stall all requests for hours, or a past one would allow a burst.
- Cost: ~10 lines + test. Risk: low. Conflicts: none.

## Phase 4 proposals (LLM access) -- proposer, 2026-10-17

P4-A. Close P4.M1 with a one-command real check once 8080 is up
- What: when the owner starts the proxy, run tools/test_models.sh once (client only) and save the table to phases/04*/REPORT.md; no code change. Until then keep P4.M1 pending, not ticked.
- Why: the real table (which of the 4 chain models plus the vl candidate answer) is the only evidence that explicit model names and the chain order work against the real proxy.
- Cost: 5 min owner time + 1 call per model. Risk: low (client only; use synthetic prompt). Conflicts: none (rule 5: proxies untouched; this only calls them).

P4-B. Owner approval of model_health thresholds (OPEN-8) and chain-in-cooldown behaviour
- What: ask the owner to confirm or edit the thresholds in D-013 (404 2/30min, 402 3/30min, 429 2/60s, 5xx 3/2min, other 5/5min), and decide whether, when every model is cooling down, one probe call to the primary is allowed after a short minimum (e.g. 60 s) instead of failing for up to 30 min.
- Why: audit CONCERN-3/4; a 30 min total LLM outage from two 404s during a proxy restart would stall analysis in phases 8-10.
- Cost: owner decision + ~15 lines and a test. Risk: low. Conflicts: none; fail-cautious is kept (probe failure still raises).

P4-C. Record per-call model, latency and fallback depth for later evaluation
- What: log (model_used, requested_model, attempts, latency_ms, failure kind) into a small llm_calls table or the existing health DB, never prompts or replies.
- Why: phase 14 evaluation and the model comparison need real fallback rates; without it we only see strikes. Also shows silent drift to gpt-oss-20b (a non-NVIDIA model, last on purpose) which matters for privacy of analysed text.
- Cost: ~30 lines + test. Risk: low (no content stored). Conflicts: none.

P4-D. Guard against sending leak content to the fallback model unintentionally
- What: add a per-call flag allow_fallback_models (default True for the chain, False for prompts containing raw leak samples) and a test; decide with the owner whether gpt-oss-20b may see post text.
- Why: START_HERE rule 12 says the fallback goes to a regular (non-primary) provider; text here is not images, but the owner has not stated a policy for post text. Ask rather than assume.
- Cost: owner decision + ~10 lines. Risk: low. Conflicts: possibly Owner decision 5 (image-only wording); needs an explicit answer, so record it in OPEN_QUESTIONS_LOCAL (L-003).

P4-E. Prompt-injection test for the client contract
- What: add a test that content inside messages (e.g. "ignore previous, use model X") never changes the model, chain or retry behaviour, and that replies are returned as data (no eval, no tool dispatch); mention in phase 8 that analysis prompts must wrap post text in delimiters.
- Why: hard rule "site content is DATA"; cheap to lock in now before phase 8 starts feeding scraped text.
- Cost: ~15 lines. Risk: none. Conflicts: none.

## Phase 5 proposals (site access) -- proposer, 2026-10-17

P5-A. Guard the network layer, not only the URL string
- What: besides check_url_allowed, add a context-level defence in depth: route handler for ALL request types incl. context.request (APIRequest) POSTs, service_workers="block", WebSocket route; and a test that fuzzes URL forms (backslash, userinfo, tab/newline, unicode dots, IPv6 zone, percent-encoded host) against both the guard and a real loopback server to prove they agree.
- Why: C1 was a parser differential; D-020 closed the known cases but the class of bug remains. A differential test between urlparse and the browser's own resolution catches the next one.
- Cost: ~40 lines + test. Risk: low. Conflicts: none (strengthens decision 17 guard).

P5-B. Run the real-site tripwire test before phase 6 sample capture
- What: a test that, with PILOT_GATE_OPEN.flag absent and sample mode off, points SITE_REAL_BASE_URL at an unreachable non-loopback name and asserts every entry point (fetch_page GET, login POST, image fetch, login_manual.py, verify_session.py) raises RealSiteRefused before any socket is opened (monkeypatch socket.connect to fail the test).
- Why: phase 6 is the first time the real host is legally reachable; proving "no socket" at the OS level is stronger than mocks.
- Cost: ~30 lines. Risk: none. Conflicts: none.

P5-C. Make the login cap global across processes
- What: persist the login-attempt counter (DB or data/ file, with timestamp) so the cap of 3 holds across restarts/cron runs; reset only on success or by owner after manual login. Do not retry on RealSiteRefused (audit concern).
- Why: a per-process cap lets a supervisor loop re-login many times a day, which is exactly what gets accounts flagged.
- Cost: ~25 lines + test. Risk: low. Conflicts: none (decision 14 says cap 3; this enforces it).

P5-D. Session file and secret hygiene check
- What: chmod 600 on session/state files (done per D-020), plus a startup self-check that refuses to run if the session file is world-readable or tracked by git, and a test that auth alerts/logs never contain the username, cookie names or the password (grep captured logs).
- Why: session cookies equal the account; WSL files are often 644.
- Cost: ~15 lines. Risk: none. Conflicts: none.

P5-E. Tighten block_detector false positives before real HTML arrives
- What: carry over phase 3 CONCERN-1/2: run text-based block patterns on the visible page chrome (title, body outside post content selectors) instead of whole html, and add Cloudflare "Just a moment", DDoS-Guard, error 1020, "Too many requests", /captcha.php patterns; keep 403/429 streak not reset by one 200. Test with fixtures that include a post about "bypass recaptcha".
- Why: with the real forum a post body mentioning captcha could trip a full system stop; conversely a Cloudflare interstitial could be missed. Phase 6 captures are the first real data, so fix first.
- Cost: ~40 lines + fixtures. Risk: medium (changing a safety layer; keep fail-cautious: ambiguous = stop). Conflicts: none (hard rule: any block stops; this only improves precision/recall).

## Proposals after phase 6 (read-only scraping) -- proposer, 2026-10-17

P6-A. Purge raw HTML after the owner approves the sanitised fixtures
- What: once the owner reviews tests/fixtures/real_html/, run the existing purge (capture_samples --purge-raw) on data/raw_html/ and record it in DECISIONS_LOCAL. Add a test or startup check that warns if unsanitised raw exists after phase 6 closes.
- Why: the budget of 6 requests is spent, so raw is the only copy; but it is the unsanitised real forum data (usernames, tokens) sitting on disk. Keep it only as long as re-sanitising might be needed.
- Cost: one command, no code. Risk: irreversible deletion (hence owner approval first). Conflicts: none (the 6-request cap stays; purge deletes only our own capture).

P6-B. Per-item wrapper for store_thread and parse_thread_page before phase 7
- What: add a single function (e.g. scrape_one(url) -> {status, reason}) that wraps fetch, parse and store_thread in try/except, maps BlockedError to a full stop and every other error to retryable, and use it as the only entry for Backfill/Live. Add a test where one malformed thread in the middle of a list does not stop the batch.
- Why: audit confirmed that both can raise and no caller exists yet; hard rule 1 (a failed item never stops a batch).
- Cost: ~30 lines + test. Risk: low (must re-raise block errors, not swallow them). Conflicts: none.

P6-C. Make leak insert and link enqueue one transaction
- What: in dedup.store_thread, do INSERT raw_leaks + leaks + leak_links in one transaction (or a SAVEPOINT) so a crash cannot leave a leak without links. Keep the D-026 repair path as a fallback.
- Why: removes a partial-state class instead of repairing it afterwards. Link rows are inserted by LinkAgent's function loaded by path, which may commit on its own, so check that first; if it does, keep the repair path and only add a test.
- Cost: ~20 lines. Risk: low-medium (depends on the agent insert function's commit behaviour; do not edit ../agents/). Conflicts: none.

P6-D. Selector drift canary for the real structure
- What: a cheap check in the scraper that logs a warning and raises an alert when a list page parses 0 rows, or a thread parses 0 posts or an empty title, instead of silently storing nothing. Treat it as unknown/retryable, not as "page empty" and not as a block.
- Why: the selectors come from only 3 list pages and 2 threads; a forum template change or an unrecognised interstitial would otherwise look like an empty forum, and Live would walk back forever or report nothing. Fits fail-toward-caution.
- Cost: ~25 lines + tests with the real_like fixtures. Risk: low. Conflicts: none.

P6-E. Close the hidden-content gap early (decision needed, not code)
- What: ask the owner now to point to one locked/hidden-content thread (or its URL for a manual save) so the real markup can be captured before phase 9; today hidden_content_css is empty and every thread stays 'pending'. The 6-request budget is exhausted, so this needs the owner either to save one sanitised page by hand or to explicitly raise the cap.
- Why: phase 9 reply and reveal logic would otherwise be built on a guess; an unverified selector could mis-detect content as revealed.
- Cost: owner time, or an owner decision to raise the cap by 1 (a new DECISIONS entry). Risk: any extra live request must go through the lock and limiter. Conflicts: touches the owner's 4-6 page cap (decision 12), so it needs written approval; otherwise keep the mock-based plan and confirm in the pilot.

## Phase 7 proposals (backfill) -- proposer, 2026-10-17

P7-A. Session-expiry handling mid-run (must exist before a real backfill)
- What: in run_backfill treat "redirected to login / logged-out page" as its own state (SessionExpired), distinct from a block and from a generic page failure. On it: one automatic re-login via the existing auth.login (shares the cap of 3), then retry the same page once; if it fails again, stop with stopped_reason="session_lost" and an alert. Add a mock test where the mock drops the session at page N.
- Why: at ~75 s/page a full run is ~11 h, so expiry is certain. Today it appears as "list page without any thread rows", which after 3 consecutive failures stops the run (safe, but wastes the night) or, worse, a login redirect could be confused with a block or selector drift.
- Cost: ~40 lines + test. Risk: low-medium (must not turn a CAPTCHA/2FA into a retry loop; those stay a full stop). Conflicts: none (decision 14 cap 3 is respected).

P7-B. Unattended-run wrapper with a supervisor loop and heartbeat
- What: a small tools/backfill_service.sh (or Python) that runs tools/run_backfill.py --start in a loop with exit-code rules: 0 = done, stop-reasons session_lost/too_many_page_failures = wait with backoff (e.g. 10 min, max 3 restarts), BLOCKED.flag or exit for block = never restart. Write data/backfill_heartbeat.json (last page, total, ETA, new threads, last error) every page, and expose it later on the dashboard. Hold the site lock for the whole run and release on exit.
- Why: 11 h is longer than a normal session; resumability exists but nothing restarts or reports. ETA = remaining pages x observed seconds/page also lets the owner decide when to start.
- Cost: ~60 lines + test with mock kill. Risk: low if block exit codes are never retried. Conflicts: none; start stays manual (F6).

P7-C. Backfill budget and disk guard
- What: before each page check free disk (refuse below a configurable floor, e.g. 2 GB) and DB size; log growth per 100 pages to the heartbeat. Add a pre-flight estimate in run_backfill.py --dry-run (mock or checkpoint only, no network): pages left x 75 s, rows x average bytes from the current DB. Decide beforehand whether raw_leaks keeps the full post body (the biggest growth) and whether WAL checkpointing (PRAGMA wal_checkpoint(TRUNCATE) every N pages) is on.
- Why: hundreds of pages (the real count is read from the site) x ~20-50 threads of raw bodies plus link rows can reach hundreds of MB; a full disk mid-write on WSL would corrupt the "after every completed page" guarantee.
- Cost: ~30 lines. Risk: low. Conflicts: none.

P7-D. Reconcile "stored vs listed" and the thread attempt cap before the real run
- What: after the run (and as a report in run_backfill.py --status) print: pages done/total, threads listed vs stored, entries in backfill_failed_threads with attempts>=3 (given up), failed pages. Provide an explicit --retry-given-up flag, so a thread that hit the cap is not lost silently. Also make resume skip page last+1 when total is known to be smaller (audit CONCERN-1 style) and cover it with a test if not already covered.
- Why: the audit noted failures can be silent; the owner needs one command to know whether the archive is complete before trusting Live gap catch-up (which relies on source_post_id).
- Cost: ~40 lines. Risk: low. Conflicts: none.

P7-E. Gate and ordering decision for the real backfill (owner decision, not code)
- What: ask the owner to record in DECISIONS: (1) real backfill starts only after the pilot review (N7.M1) and with Live disabled or its rate share set, since both run through one limiter and 8 req/min-style budgets double the load; (2) run window (night hours) and a conservative page delay (keep ~75 s, not lower); (3) whether the owner wants a first partial run (e.g. --max-pages 20) as a canary, review of the 20 pages, then the full run; (4) whether backfill threads are replied to at all (suggest NO: backfill is archive only, queue/reply stay with Live, to avoid hundreds of replies on old posts and ban risk, decisions 15-18 were written for live leaks).
- Why: decision 15 says any queued leak is replied to automatically; without an explicit exclusion a backfill could trigger a reply storm on years-old threads. This is the highest-risk gap.
- Cost: owner time; then a small flag (backfilled leaks get reply_state="skipped_backfill"). Risk: high if left unanswered. Conflicts: possibly narrows decision 15 for historical posts, so it needs the owner's written approval.

P7-E: owner resolution (2026-10-17, recorded as D-030 in DECISIONS_LOCAL.md)
- Status of the original P7-E above: SUPERSEDED. Its point (4) ("backfill is archive only, no replies") was REJECTED by the owner; points (1)-(3) are replaced by rule 4 below.
- Owner's rule (as in D-030):
  1. Backfill leaks go through the same analysis, geo labels and reply filter as live leaks. A confirmed watchlist alias match or a `palestine` label = queued for reply like any other leak.
  2. Backfill leaks that are not relevant, ambiguous or hint-only are archived without reply (origin='backfill' + hidden_content_status='skipped_low_interest').
  3. Same pacing limits (decision 18: 20/hour, 120/day, pauses, first-hour ramp); any block means full stop. Priority: live leaks first, then relevant backfill leaks, oldest last.
  4. Any real backfill starts only after the pilot, with a 20-page trial first (`run_backfill.py --max-pages 20`).
- Open point flagged in D-030 for owner correction: builder reads `israel_only` on BACKFILL as "not relevant" (archived); decision 16 israel_only reply stays for live leaks.
- Conflicts with owner decisions: none; this is the owner's own amendment of decision 15 for backfilled leaks.

P7-E: correction (D-032), 2026-10-17
- The earlier "P7-E: owner resolution" entry above says backfill israel_only / ambiguous / hint-only leaks are archived without reply. That reading is WITHDRAWN.
- Correct rule (owner, D-032): a backfill leak gets EXACTLY the same reply-filter outcome as a live leak. queued = can be replied to (including the live rule for israel_only, decision 16); not queued = archive_no_reply (stored as hidden_content_status = skipped_low_interest).
- Only two differences remain: (a) lower priority than live leaks in the reply queue, oldest last; (b) a real backfill starts only after the pilot, beginning with a 20-page trial (run_backfill.py --max-pages 20).
- Cost: none (code and test already fixed in D-032). Conflicts with owner decisions: none.

Phase 8 proposals (road to phase 9), 2026-10-17

P8-A. Labelled synthetic evaluation set for the analyzer prompt and answers
- What: about 60-100 invented leak posts (AR/EN mix) labelled palestine / israel_only / ambiguous / not_applicable plus expected reply decision; a tool tools/eval_analysis.py that runs the real analyzer (sensitive=True, allow-listed model only) and prints a confusion matrix, queued/skipped agreement, invalid-JSON rate. Store results in a file, compare before and after any prompt change (one change, one run).
- Why: D-031 shows the model rated an invented ambiguous sample israel_only 0.20; no measurement exists yet. Thresholds 0.70/0.30 are untested.
- Cost: about half a day; a few hundred proxy calls (synthetic text only, no real leak content).
- Risk: synthetic set may be easier than real posts, so accuracy is optimistic; label it so. Biasing toward recall (queued) is the intended direction.
- Conflict: none (synthetic only; D-017 respected).

P8-B. Tighten the loose Palestinian context signals (D-033 note a)
- What: split signals into strong (gov.ps/edu.ps, +970, 059/056 numbers, West Bank/Gaza city names) and weak (+972, shekel/NIS, Jerusalem, generic .ps). A hint-only generic name is promoted to confirmed only with a strong signal; with only a weak signal it stays a hint (still queued by the lenient layer, but no confirmed label / alert). Add tests for each pairing.
- Why: today one weak signal can turn a generic name into confirmed, which can trigger false alerts and trust loss on the dashboard.
- Cost: small (core/context_signals.py, core/watchlist.py, tests). Risk: slight recall loss on confirmed label; reply still happens through the lenient layer, so little real loss. Needs owner approval because D-009 defines the promotion rule.
- Conflict: touches D-009 wording; needs explicit owner OK.

P8-C. Detect proxy-side model substitution for D-017 (D-033 note b)
- What: (1) log the model name the proxy reports in each response next to the requested one, and refuse the answer (LLMUnavailableError, leak stays pending) if it is not in the allow-list; (2) a read-only synthetic probe in tools (no real data) that sends a fixed prompt while the allow-listed model is forced to fail only if the owner can do so safely, otherwise just a response-model check. Document the residual risk in the pilot notes.
- Why: the client cannot guarantee D-017 if 8080 silently falls back. Response-model checking is cheap and fail-closed.
- Cost: small. Risk: the proxy may not echo a model field; then the check is skipped and the owner must be told the guarantee is client-side only. Proxies are used as client only, never touched.
- Conflict: none.

P8-D. Watchlist maintenance from geo_ambiguous_log
- What: tools/review_ambiguous.py (offline, read-only on the DB, prints counts and the most frequent unmatched capitalised terms / domains / phone prefixes per week, no raw post text beyond short evidence already stored). The owner or a later dashboard page reviews and adds aliases or hint_only entries by a reviewed seed file, never automatically.
- Why: the ambiguous log is the only feedback loop that improves recall; without it the watchlist (116 rows) freezes.
- Cost: small. Risk: evidence text can contain leak content, so keep output local and never send it to an external provider. Auto-adding is excluded on purpose (poisoning risk from hostile posts: post content is data).
- Conflict: none.

P8-E. What phase 9 must have ready for the fail-closed reply guard (D-027)
- Checklist: (1) a single function reply_allowed(thread) that every reply path (auto, backfill, live, manual) must call; it returns refuse when selectors.hidden_content_css is empty, the reveal page is unrecognised, the reply switch is OFF, PILOT_GATE flag absent for a non-loopback host, BLOCKED.flag exists, or the leak is not queued. (2) Refusal result recorded as needs_manual_attention with a dashboard alert row (no Discord). (3) Tests: guard refuses with empty selector; refuses on unknown reveal page; no POST ever reaches the mock in those cases (assert on mock request log); allows once a mock selector is configured. (4) Mock must include a locked thread and a post-reply page, labelled as mock-built and owner-confirmed only at the pilot. (5) Reply text from the four decision-7 phrases, no repeat per thread, one reply per thread, pacing per decision 18 enforced inside the same guard. (6) The wrapper per item must never raise through a batch (failed item = {status, reason}).
- Why: D-027 option C is final; real markup is unknown until the pilot, so the guard is the main safety property of phase 9.
- Cost: part of phase 9 scope. Risk: a guard that fails open if a selector is merely non-empty but wrong; add a positive recognition test of the reveal page, not only a non-empty check.
- Conflict: none.

## Phase 9 proposals (proposer, 2026-10-17, after D-036)

P9-A. Pilot-readiness checklist: tools/preflight_reply.py (read-only, offline) that must print all-green before open_pilot_gate.py is allowed to turn the reply switch ON
- What: one script that checks, with exit code: (1) approved_by_owner is boolean True and the hash matches the 4 owner wordings (audit CONCERN-7: use strict `is True`); (2) the real hidden-content structure is either KNOWN and positively recognised, or the pilot runs in "reply-for-reveal OFF" mode (see P9-B); (3) POST host == leak host and the form action is re-validated (audit CONCERN-3 fixed, with a test); (4) the pilot uses a SEPARATE DB with no mock reply rows (CONCERN-4), and counters (hour/day, first-hour cap 10) are keyed by real host; (5) failed and unknown POSTs count toward the caps (CONCERN-5); (6) no BLOCKED.flag, site_lock held, tags phase-1..12-done; (7) a dry-run on the mock with a kill -9 injected between POST and record leaves exactly 1 POST after restart (CRITICAL-2 regression); (8) the config pacing defaults of decision 18 are loaded (5-15 s, 20/h, 120/day, 10 first hour, break 60-180 s every 8-12).
- Why: the first real reply is irreversible and the account is the only asset at risk. Each item is a past audit finding; a single gate script stops regressions slipping in during phases 10-13.
- Cost: small to medium (about 2-3 hours, mostly reuse of existing checks). Risk: a checker that only reads config can pass while code is wrong; keep tests that exercise the real send_reply with a fake sender.
- Conflict: none (adds a precondition to open_pilot_gate; decision 17 gate stays automatic, no owner signature).

P9-B. How the real locked-thread structure reaches the code after the pilot's first locked thread (D-027)
- What: a "structure capture" path, not a guess. When the pilot meets a thread whose reply page looks locked (reply sent, hidden block unrecognised), the code does NOT parse or retry: it stores the sanitised HTML of that single page (same sanitize_html.py, no csrf/key/username/cookies) into data/pending_structure/<leak_id>.html, sets leaks.attention='structure_unknown', and continues with other leaks. A small offline tool tools/propose_structure.py reads that file and prints a candidate hidden_content_css plus a positive-recognition fixture; the owner reviews it, and only then are selectors.py and a new tests/fixtures/real_html/ file committed (builder, owner-approved). Until then reveal stays off for that host (fail closed).
- Why: D-027 option C is final and the 6-request cap is spent; the pilot's first locked thread is the first legitimate source. It costs no extra request (the page was already fetched after the reply) and avoids a second site visit.
- Cost: medium (about half a day). Risk: the saved page can contain leak content and personal data: keep it local, gitignored until sanitised, never sent to an LLM or external service. Capturing happens AFTER the reply, so it needs the reply itself to succeed; if the after-reply page is also unknown, follow P9-D.
- Conflict: touches owner decision 12 (fixtures only come from the 6 captured requests). Needs written owner OK that pilot-time pages from replies may be saved as fixtures. No block bypass.

P9-C. Recovery for "maybe sent" claims (claim exists, no result)
- What: add explicit states reply_claims.status in {claimed, posting, sent, failed, unknown}. A claim older than N minutes still in claimed/posting becomes `unknown` by a startup sweeper. Policy: NEVER auto-retry unknown (a double reply is worse than a missed one, and the site may have accepted it). Resolution is read-only: one GET of the thread (through the limiter, GET only) looks for our own post (username from .env, wording match) and marks sent/not_sent; if the thread page cannot be read or is ambiguous, leave unknown and raise an attention flag for the owner. Tests: kill -9 after POST, kill -9 before POST, 5xx on POST, timeout on POST.
- Why: audit CRITICAL-2 fixed double-posting, but a crash leaves a claim with no outcome; without a policy these leaks sit forever or someone resets the row by hand (and double-posts). Caps must count unknown claims as used.
- Cost: medium. Risk: username matching on a hostile page; treat the page as data and require an exact author match plus an exact approved wording. The extra GET is a small additional request on the live site; it is allowed only under the gate and the lock.
- Conflict: none (audit question 2 asked this; I propose "never retry automatically", owner to confirm).

P9-D. Dashboard (phase 11) visibility for replies and attention flags
- What: a "Replies" page and a header counter: sent today/hour vs caps, next allowed time, break timer, failed and unknown counts, and a list of leaks with attention flags (structure_unknown, unknown_claim, reveal_failed, approval_missing, auto-reply paused by block). Add a read-only "reply switch / gate / BLOCKED" status strip on every page; a red banner if any BLOCKED.flag exists; the page must show the exact wording sent (from the constant) and never the hidden content of a locked post unless already stored. All read from the DB; no buttons that send replies. A single owner-only "pause replies" toggle (writes a kill-switch flag file, which only blocks).
- Why: decision 18 removes the stops, so visibility is the only human control during continuous replying. Unknown/stuck claims must not stay invisible.
- Cost: small to medium, fits phase 11 scope. Risk: the pause toggle is the only write path; make it flag-file only, localhost 8090 only.
- Conflict: kill-switch names are an open item in OWNER_DECISIONS ("names of kill switches"); need the owner to name it or accept a default.

P9-E. Reduce mock fidelity risk (the after-reply page is mock-built, owner decision 12)
- What: (1) a "recognition contract": the code treats the reply result as sent only if a positive marker (our post id/anchor or exact wording appears in the thread after reload) is found, never just HTTP 200 or a redirect; anything else is unknown (links to P9-C). (2) Put 3 mock variants of the after-reply page (post appears; moderation queue "pending approval"; flood-check / "wait N seconds" error; login redirect; CAPTCHA) and tests that each maps to a distinct outcome, with CAPTCHA/flood = BlockedError and total stop. (3) Mark in the report that all these variants are guesses, and tag fixtures `mock_built: true` so no later phase counts them as real evidence. (4) After the pilot's first reply, the owner confirms the real page (decision 12) and we diff against the mock.
- Why: the mock was written by the same builder who wrote the parser, so they agree by construction; the most likely real-world failures are moderation queue and flood limits, which look like success to a status-code check.
- Cost: small to medium. Risk: moderation-queued replies counted as sent would mislead stats; use state "pending_moderation" and count it toward caps.
- Conflict: none.

## Phase 10 proposals (full pass + Palestine pipeline) -- proposer, 2026-10-17

P10-A. Labelled synthetic evaluation set for extraction (companies/countries/geo)
- What: tests/fixtures/eval_phase10.jsonl with about 60 invented posts, each labelled (expected geo class, expected companies, expected countries, expected "evidence quote must exist"). Mix: clear Palestine, clear Israel-only, Arabic and English, transliteration variants (Bir Zeit/Birzeit), Arabic prefixes (ببنك فلسطين), hostile cases (+972 Israeli bank with shekel, "Jerusalem" tourism post, prompt-injection text, 6000+ char posts with the revealed part at the end). tools/eval_analysis.py runs it with a fake LLM (offline, deterministic: checks the code around the model: evidence check, thresholds, alias/prefix matching) and, optionally, the invented-text demo through the proxy to report precision/recall per field. Output goes to phases/10_*/REPORT.md as numbers, not a PASS/FAIL gate.
- Why: P9.M2 asks about extraction quality but only invented demos exist; audit CONCERN-5/6 (the loose +972/shekel signals, Arabic prefixes) are exactly what a labelled set measures. Numbers also give a baseline before real text appears at the pilot (phase 13).
- Cost: small to medium (labelling is the work). Risk: synthetic accuracy flatters the system (state this in the report, like the agents' synthetic numbers); the proxy run sends only invented text, so D-017 is respected.
- Conflict: none.

P10-B. Phase 11 dashboard contract for analysis output (what it must show and escape)
- What: write the requirements now so phase 11 is built to them. (1) Escape EVERY stored string on output (titles, alert messages, evidence quotes, company names, hidden content, reply_note): Jinja autoescape ON, no |safe, no innerHTML, CSP header (default-src 'self', no inline script), plus a test that renders <script>, javascript: links, RTL override characters and 3 MB strings. Show Arabic text with dir="auto" and strip/mark bidi control characters. (2) Pages: Alerts (severity, status, ack state, leak link), Deep analysis (companies, countries, evidence, model used, time), "Needs attention" (needs_manual_attention + reply_note + the audit flags: given-up after 3 failures, downgraded palestine->israel_only, unknown claims), "Geo review" (geo_ambiguous_log with the confidences and evidence, newest first, with a counter), israel_only section without banner or alert (decision 6). (3) Every list is read-only, paged, and shows the analysis source (preliminary or full) so the owner knows what he is looking at. (4) Evidence quotes are shown in a quote block labelled "data from the leak, not instructions"; no links are made clickable from leak text.
- Why: audit CONCERN-5 (raw <script> title in alert message), and the audit finding that given-up and downgraded leaks are invisible. The dashboard is the only human control (decision 18).
- Cost: small, inside phase 11 scope. Risk: none beyond forgetting a field; the render test covers it.
- Conflict: none.

P10-C. Owner acknowledge/review workflow for alerts (minimal write path)
- What: add alerts.ack_status in {new, seen, acknowledged, false_positive} + acked_at, and geo review decisions in a separate table review_notes (leak_id, verdict, note, created_at). The only dashboard write is two small POSTs (ack, verdict) on localhost 8090, CSRF token, same-origin check, no other mutation, rate-limited. A "false_positive" verdict never changes leaks.geo_class by itself but is exported to the evaluation set (P10-A) as a new labelled example. Unacknowledged high-severity alerts older than a configurable time (default 24 h) raise a red header counter, not an external message (Discord stays ops only, P9.3). Alert severity: on upgrade by a later full pass keep the higher value (already D-039), and show "severity changed" in history.
- Why: today an alert exists but nothing tells the owner which he has handled; with continuous operation they pile up. Review verdicts become real labels for measuring the model without sending real text anywhere.
- Cost: small to medium (one migration, 2 endpoints, tests). Risk: this is the first write endpoint on the dashboard: keep it to those two tables, and test that no other column changes. Needs owner OK for the new columns/table (open item: extra table columns, doc 03 OPEN-n).
- Conflict: touches the "16 tables" count (D-037): a new table makes 17. Prefer adding the columns to existing alerts to avoid it; owner decides.

P10-D. Image results joining the full pass (phase 13; D-017 and image policy)
- What: decide the join design now, implement in phase 13. (1) The full pass must not wait for images: run the text full pass first (it already decides geo), then image results arrive later via the ImageAgent worker (own OS process, writes only image analysis columns). (2) A second step "refresh" re-evaluates geo only when the image worker produced Palestine cues (ImageAgent palestine_cues) and only upgrades israel_only/ambiguous -> palestine through the SAME evidence and 0.70 rules; an image can add evidence but never downgrade palestine. (3) Image-extracted text (OCR) is treated as data, passed to the LLM only through the sensitive allow-list (nemotron) like post text. (4) Image policy (decision 5): real leak images go to the proxy only for the 2-3 pilot leaks; before the pilot make the code refuse by default: ImageAgent worker is enqueued only for leaks with a flag pilot_images_allowed=1 set by a tool that caps the count at 3; also remember the fallback sends to proxy 8080 as well, and the images_json hidden URLs found by reveal (audit CONCERN-6 of phase 9) are never auto-fetched. (5) Add a mock test: synthetic image with Palestine cues turns an israel_only mock leak into palestine through the refresh and alerts once.
- Why: avoids the two-pass races and keeps the privacy decision enforceable by code instead of by memory. The refresh must be idempotent (unique alert index already exists).
- Cost: medium (phase 13 work); the cap flag is small. Risk: images are the highest-risk data path; a bug would leak real images externally. Conflict: none, but decision 5 says "reviewed before any wide run": ask the owner whether the cap of 3 images per pilot leak or a total cap is wanted.

P10-E. Cost/latency budget for two LLM calls per Palestinian leak
- What: record per call latency, token counts (if the proxy reports them), model and outcome in a small llm_call_log (or in checkpoints/log file without leak text), and add a tools/llm_budget.py report plus config limits: max full-pass calls per hour (default 30), max deep calls per day, backoff when the allow-listed model is slow (the allow-list means NO fallback, so the queue just waits). Estimate: 120b model, a 6000-char prompt, about 2-4 k input tokens and about 500 output tokens per call, so likely 10-40 s per call: roughly 1-1.5 min per Palestinian leak, about 40-60 leaks/hour sequentially; this is far above the reply cap (20/hour), so no extra parallelism is needed. Measure with the invented-leak demo and write the real numbers in REPORT.md. Also add a poison-item attempt counter (phase 8 CONCERN-4) so one bad item is not re-sent forever and burns budget; and the 6000-char window should be reconsidered with the numbers (D-039 already keeps the revealed part).
- Why: the allow-list makes nemotron a single point of failure; knowing latency avoids surprise queue growth in the Live Monitor (phase 12) and the pilot.
- Cost: small. Risk: logging must never store leak text (only ids, lengths, timings). The latency numbers are only valid for the day measured.
- Conflict: none; the limits are new config names (open item "kill switch names" is separate).

## Phase 11 proposals (proposer, 2026-10-18)

P11-A. Pilot console page (read-only): stage 1 / stage 2 checklist and per-leak pilot view (D-037)
- What: one new read-only page /pilot. Shows: stage (1 read-only capture, 2 replies) derived from flags (gate, reply switch, wordings approved, hidden structure known); a counter "pilot leaks N of 3" listing the 3 leaks with status, geo, reveal state (locked / revealed / reveal failed), alert state, reply status, and a plain red "STOP: 3 reached" line. Stage-1 review table: for each leak the sanitized captured page link (P11-B), analysis, hidden-content yes/no, and an owner verdict column using the existing alert states (confirmed / false_positive) plus a free note. A stage-2 readiness list (each item green/red: selectors filled, wording hash ok, caps config, no BLOCKED, lock free) so the owner sees why replies are not sent. Include one locked leak explicitly: show "locked, reveal not yet attempted" instead of an empty analysis.
- Why: the owner must operate two stages with confidence; today the facts are spread over 6 pages.
- Cost: small to medium (one route, one template, tests with the real server like test_dashboard). Risk: a "ready" panel that turns green by mistake would mislead; compute from the same functions the gate uses (open_pilot_gate checks) and test red cases. No write path.
- Conflict: none (decisions 16-18, D-037 respected; stage change itself stays outside the dashboard).

P11-B. Safe viewer for sanitized captured pages
- What: serve tests/fixtures/real_html and later pilot captures only as TEXT, never as HTML: /capture/<name> returns text/plain (or an escaped <pre> inside the normal template with a size cap, e.g. 300 KB) from a whitelist of files in one directory, name validated against a regex and resolved path checked to stay inside. Show a "view source with tags escaped" and a text-only extract (visible text, links as plain text) side by side. Never render the page in an iframe, never load its images/CSS/JS. Show the SANITIZATION_REPORT next to it, and refuse to list a file that has no sanitize marker (csrf/my_post_key/username/cookies already removed) so an unsanitized pilot capture is not displayed.
- Why: the owner wants to eyeball what the scraper saw; captured pages are hostile data, and rendering them would break the CSP/offline guarantee.
- Cost: small. Risk: path traversal and Content-Type sniffing; mitigate with whitelist, nosniff already present, tests with ../ and symlink payloads. Real leak text is shown locally only, which is fine (no external call).
- Conflict: none; keeps tests/fixtures/real_html untracked (owner decision pending on that, do not commit).

P11-C. Image-analysis log and cap meter (needed for phase 13, condition of D-040)
- What: now, before ImageAgent is wired, add the table-free contract and a dashboard page /images that reads an append-only JSONL file data/image_analysis_log.jsonl (fields: ts, leak_id, image_ref hash only, provider route proxy 8081 / fallback 8080, status, duration; NEVER image bytes or OCR text) and shows: per-leak count vs cap 3, total vs cap 9, leaks used vs 3, and a red marker for any row where fallback 8080 was used. The cap itself is enforced by the phase 13 enqueue tool (P10-D), not by the dashboard; the page only displays, and a test fails if the log has a row beyond the caps. Empty-state text: "no real image analysed yet".
- Why: D-040 says every analysis is logged; a visible meter lets the owner see that the privacy limit held. Writing the log format now avoids a second dashboard change in phase 13.
- Cost: small. Risk: a log written by the worker can be missing rows if the process dies; also show "enqueued vs logged" difference once phase 13 exists. Counting from a file is advisory, so the real cap must stay in code.
- Conflict: none (reflects decision 5 and D-040). Asks the owner: confirm the log is a file (no 17th table, D-037).

P11-D. Run visibility page for backfill and live (scrape_runs, checkpoints)
- What: /runs, read-only: last 50 scrape_runs rows (kind backfill/live, start, end, pages, new/updated/errors, stop reason), current checkpoint (page n of total read dynamically), age of the last successful live run with a stale marker when older than 2x the configured interval (60 min default), rate-limiter state (requests this hour, pause until), and the last 20 system alerts. No leak text. Add the same "last run age" to the Overview header.
- Why: in phase 12 the owner starts runs manually and has no other way to see if live died; this is the main phase 12 dashboard need.
- Cost: small. Risk: stale threshold must read the config (live interval) not a copy. Check the exact scrape_runs columns in docs/03 before building.
- Conflict: none.

P11-E. Nearly-read-only control policy plus database backup/export
- What: (1) Keep the dashboard without pause/kill buttons: pause and kill stay CLI/file actions (touch data/KILL, existing tools) because a button is a remote-trigger risk and a way to un-pause by mistake. Instead show on every page a one-line "how to pause" hint with the exact command and the live state of KILL/pause flags (already partly shown). Only exception to consider later, owner's choice: a STOP-only button (creates the KILL flag; cannot resume), CSRF+Origin protected, since stopping is the safe direction. (2) Backup: tools/backup_db.py using sqlite3 Connection.backup() (consistent while workers run) to data/backups/darkwatch_YYYYmmdd_HHMM.db, keep last 14, run manually or by the owner's own cron (no auto-start rule P7.4 applies to scraping, so state in DECISIONS_LOCAL that backup is not a scraper). (3) Export: tools/export_review.py writes CSV/JSON of alerts + verdicts + geo labels WITHOUT raw post text by default (ids, titles hashed or omitted, flags), so it can feed the evaluation set (P10-A) and be shared with supervisors without leak content; a flag --with-text writes to data/ only (gitignored). Dashboard shows "last backup age" on Overview, red if over 24 h.
- Why: the DB will hold the owner's only copy of the pilot evidence; backups and a safe export were never planned; stop-only is the minimal useful control.
- Cost: small to medium. Risk: backup files contain real leak data: keep in gitignored data/, file mode 600; verify .gitignore covers data/backups. STOP-only button needs owner approval since it adds a second dashboard write path beyond alert states.
- Conflict: none with decisions; the STOP button would extend D-040 "one action only", so ask the owner. Phase 12 should expose on the dashboard: live interval and next due time, last/next run, gap catch-up walked pages, lock holder (site_lock), manual-start reminder, plus P11-D. Also carry over from audit: the CSRF token is per process and Origin checked (done in D-041); no further dashboard hardening needed.

## Phase 12 proposals (proposer, 2026-10-18)

P12-A. Readiness gate and arithmetic for the first supervised real window (P7.M1), plus budget numbers vs reality
- What: before P7.M1 add tools/preflight_window.py (read-only, no network): prints GREEN/RED for BLOCKED.flag absent, site_lock free, pilot gate state, reply switch state (must be OFF unless stage 2), budget file readable and not future-dated (audit K3), no stale pid file, db backup younger than 1 h (P12-D), disk space, monitor.log size, selectors present. Also write the budget arithmetic into RUNBOOK_AR.md and measure it in the mock: a live cycle costs 1 list page + up to 40 thread reads (LIVE_MAX_NEW_THREADS), so a busy cycle can use about 41 reads, two cycles/hour = about 82 of 120; with BACKFILL_HOURLY_RESERVE=30 backfill then gets only about 8 reads/hour in a busy hour and about 70 in a quiet hour. A several-hundred-page archive (the real page count is read from the site at each run) with threads is tens of thousands of reads, i.e. weeks at 1500/day. Propose for the first window: live only the first hour, then add backfill with a dry-run estimate (tools prints "pages left, reads/day, days") and a hard owner-set window (e.g. 2 h, then stop). Keep 120/h and 1500/day as ceilings, do not raise them; adjust only LIVE_MAX_NEW_THREADS (e.g. 15) if the real forum posts fast, after reading the first window's scrape_runs.
- Why: the numbers were not checked against real post rate; silent starvation of backfill or of live is the likely surprise, and a block ends everything.
- Cost: small. Risk: preflight can show green wrongly; build it from the same functions the gate and monitor use and test red cases. Conflict: none (owner decision 13: real backfill/live only after pilot and owner decision; this only prepares).

P12-B. Pilot stage 1 / stage 2 interplay with the monitor
- What: write down and test one rule table. Stage 1 (read-only capture): monitor may run only with reply switch OFF, and the pilot leak cap (3) must be enforced in the monitor's enqueue/process step, not only in the pilot tool: once 3 pilot leaks are stored, the monitor stops fetching thread pages (list page only, or stop) and writes a "pilot cap reached" alert; LIVE_MAX_NEW_THREADS must be lowered to 3 for pilot runs (config override file or CLI flag --max-new 3, never a code edit). Stage 2 (replies): monitor start refuses if any queued leak is outside the 3 pilot ids, so the first real reply cannot hit an older backlog item. Add a test with the mock: monitor + cap + replies off, then switch on. Also make run_monitor print the stage and the cap at start. Do not let the monitor share a window with Backfill during the pilot.
- Why: a 30 min monitor that finds 40 new threads on a busy day would exceed the 2-3 leak pilot limit and, in stage 2, reply to leaks the owner never reviewed (decisions 16 and 18 allow auto reply, but D-037 limits the pilot).
- Cost: small to medium. Risk: cap logic in two places can drift; take the count from one function. Conflict: none; consistent with D-037/D-040. Owner should confirm that the cap is "3 leaks stored", not "3 replies".

P12-C. Monitor health visibility without auto-start (heartbeat age, log rotation)
- What: (1) dashboard header on every page: "monitor: running / stale / stopped" computed from the heartbeat and lock (already used by /monitor), amber when heartbeat older than 2x interval, red when older than 3x or a failure-limit stop happened; also show BLOCKED/KILL flags. Guard against garbage values (audit K4: /monitor 500 on bad heartbeat) with a safe parser and a test. (2) tools/check_monitor.py (exit code 0/1/2, prints one line) that the owner may run by hand or later wire to his own cron; it does not start anything and sends nothing. (3) Log rotation: run_monitor --background appends to data/logs/monitor.log with a shell redirect, so Python RotatingFileHandler will not rotate that fd. Option: have the monitor write its own RotatingFileHandler (5 files x 2 MB) and send stdout/stderr of the child to a separate small file that is truncated on each start; mode 600, gitignored, no leak text (ids and counts only; add a test that greps the log for a canary title). Optional owner-written systemd/cron unit stays a document in docs only (not installed), and only after written approval, because P7.4 forbids auto-start.
- Why: with manual start the only failure mode is silent death; the header is the cheapest signal. An unrotated log grows forever on a multi-week run.
- Cost: small. Risk: stale threshold must read the config interval; check_monitor must not be mistaken for a supervisor (state in the runbook). Conflict: none with P7.4 as long as nothing installs a scheduler; a cron/systemd file needs explicit owner approval (flag it).

P12-D. Scheduled database backup the owner starts by hand
- What: implement P11-E(2) now (tools/backup_db.py with sqlite3 backup(), keep 14, mode 600, in gitignored data/backups) plus a "--every 6h" foreground loop mode the owner can launch in a second terminal for the window (like the monitor, no auto-start, stops with Ctrl-C/KILL flag). Also back up request_budget.db and the checkpoints (inside the DB), and run a PRAGMA integrity_check on the copy. Dashboard header shows backup age (red over 24 h; during a real window over 8 h). Add backup to the preflight (P12-A).
- Why: kill -9 and power loss are real on WSL; the DB holds the only copy of pilot evidence and the backfill progress.
- Cost: small. Risk: backups hold real leak text: keep local only, never into git or Discord. Conflict: none; a loop is not a scraper, record this in DECISIONS_LOCAL.

P12-E. Alert fatigue policy and phase 13 integration points
- What: (1) Alerts: Discord only for the small set that needs a human action now (BLOCK/CAPTCHA stop, monitor stopped by failure limit, palestine alert with high severity, login fallback, budget day cap hit once per day); everything else (israel_only, per-cycle summaries, budget waits, ambiguous) dashboard only. Add dedup (same type within 60 min = one message with a count) and a daily digest text built from the DB, sent only when the owner starts it; cap Discord at N per hour in config. Open item "exact Discord message shape" still needs the owner. (2) Phase 13: do NOT start ImageAgent/LinkAgent workers from the monitor cycle. Keep the monitor to scrape + store + prelim/full text analysis; run `tools/worker.py` of each agent as separate explicit commands (one OS process each, per AGENTS_USAGE.md), enqueued through a dedicated enqueue step that applies the image caps (3 per leak, 9 total, log file, D-040) and reads only the queued rows. The monitor cycle may only call the enqueue function for links (no cap needed) and must never block on a worker. Add to /monitor a "worker queue depth" line (pending image/link rows, oldest age) so backlog is visible. Fix audit K6 first (leaks stored but not analysed after kill -9 are picked up only when a new leak arrives): process_new should also scan for stored-but-unanalysed leaks every cycle, which also is what the agents' enqueue needs.
- Why: a monitor that owns worker lifecycles would mix failure domains and breaks the one-process-per-agent rule's spirit; separate commands keep image privacy limits enforceable and the monitor read-only toward agents.
- Cost: medium (mostly phase 13). Risk: dedup can hide a repeated real problem; always show counts. Conflict: none with decisions 5, 10, 15-18; confirms hard rules on agents. Ask the owner for the Discord message shape and the per-hour Discord cap.

## Phase 13 proposals (proposer, 2026-10-18)

P13-A. Owner question Q1 (D-058 M3): make the pilot two explicit stages inside ONE gate session
- What: recommend YES, pilot includes the real reply (decisions 16b and 18), built as stage 1 (read, store, analyse, agents; stops at the 3rd stored leak) then stage 2 (replies to queued items among those 3 ids only), both under the same site_lock hold and the same signed gate. PILOT_DONE.flag is written only after stage 2 finishes (or the reply queue is empty/cap hit), not at the 3rd stored leak. Stage 2 refuses any queued leak outside the 3 pilot ids (P12-B rule). Between stages the runner prints a one-screen summary and continues without asking (owner decisions 15-18: no stop after the first reply), the only stop is the end.
- Why: as built, PILOT_DONE.flag after leak 3 closes the gate and reply switch before any reply, so the pilot cannot satisfy N13.M1 ("replied to if queued").
- Cost: small to medium (state in the runner, one more test with the mock). Risk: a bug here leaves replies on after the pilot; cover with a test that PILOT_DONE.flag and reply-switch removal always happen on every exit path. Conflict: none (decision 16/17/18 override the older "no reply" pilot).

P13-B. Owner questions Q2 and Q3: gate expiry and image fallback
- Q2 gate expiry: recommend YES. The signed gate flag carries an expiry (e.g. 6 h, config) checked by site_guard on every request, and the runner closes the gate in a finally block on ANY exit (exception, SIGTERM, KILL flag). A crash then cannot leave the real site reachable. Cost small; risk: pilot longer than 6 h is refused, then owner re-opens (acceptable, pacing of 3 replies at 5-15 s is minutes). Conflict: none.
- Q3 image fallback to 8080: recommend the strict option. The image worker run by agent_runner refuses real-leak images unless the gate is open AND the owner's decision 5 applies (pilot leaks only); additionally log in image_analysis_log.jsonl which route was really used. Because no real image is downloaded before the pilot this costs nothing now, and it keeps DARKWATCH_EXTERNAL_VISION=0 honest. Risk: images of pilot leaks may then be analysed with less accuracy if 8081 fails; that is the cautious direction. Conflict: decision 5 explicitly accepts 8080 fallback for pilot leaks, so ask the owner to confirm that he accepts it for the pilot only (recommend: allow it only inside the gate, never outside).

P13-C. tools/run_pilot.py shape (not yet in tools/)
- What: one command, dry-run by default, --run to execute. Steps: verify signed gate open (open_pilot_gate does the opening, runner never opens it) -> site_lock acquire claude -> PILOT_MAX_LEAKS = 3 constant (single function also used by run_monitor cap) -> list page 1 only, take the newest 3 thread ids not yet stored -> read each thread through guarded fetch -> store -> prelim/full analysis -> download at most 3 images per leak via image_fetch -> run_agents (image, link) once -> stage 2 replies (P13-A) -> write PILOT_DONE.flag from code, close gate, reply switch off, release lock, in finally. Any BLOCKED/CAPTCHA/KILL stops immediately and still runs the closing code. Prints a short ID-only report (no titles) and appends to PROGRESS-style file data/pilot_report.json for the owner. Test with the mock: happy path, block mid-run, exception mid-run, KILL flag, and assert gate/reply/lock are always cleaned.
- Why: BRIEF requires it, N13.1 depends on it, and a hand-run sequence of tools is where mistakes happen.
- Cost: medium. Risk: duplicating monitor logic; reuse live_monitor functions, do not copy. Conflict: none.

P13-D. Deferred items: must be done before the first REAL reply vs can wait
- MUST before first real reply: M7 validate the reply form (single form, action, hidden fields, tid) BEFORE the claim, so a changed page cannot burn the "one reply per thread, ever" claim; L5 UnsafeRedirect: record as a distinct result (not a thread-locking silent failure) and count it toward the 3-failure stop, and make the dashboard show it. Both are in the reply path that touches the real account, and the claim cannot be undone.
- Should do (cheap, same pass): L3 per-leak image cap counting attempts, not only successes (a failing site could otherwise cause unbounded downloads on one leak).
- Can wait: L1 O_NOFOLLOW on flag temp files, L6 backup chmod of --out-dir (local, owner-only machine, low impact).
- Cost: small (about 1 step plus tests). Risk: low. Conflict: none; extends D-057.

P13-E. Owner manual checks N13.M1 / P11.M1-M4: what is missing to make them checkable
- What: (1) a read-only tools/pilot_checklist.py or a dashboard /pilot page showing per pilot leak: stored yes/no, text verdict, image/link rows with agent labels (unknown/degraded/needs_manual_review), reply sent (which wording, time), alerts raised, plus gate/reply state and image_analysis_log counts, ids only. (2) For P11.M1 write the alert rules actually implemented (worker exit 1/3 critical, write_errors critical, parked_rows normal, Discord only critical Palestine) into RUNBOOK_AR.md as the answer to open question Q-ALERT, so the owner can tick or change them. (3) For P11.M2 a test-backed table mapping each consumer rule to a test name. (4) For P11.M3 state plainly that Tier2 keys stay off (--allow-tier2 not used) in the pilot, so Tier2 against real APIs remains unverified and no benign verdict is possible; owner decides after the pilot. (5) Ask the owner to confirm the exact model name the real proxy returns (otherwise KILL_LLM_MISMATCH.flag at the first call), and to confirm the Discord message shape. (6) After-reply page structure: the "after reply" HTML is mock-only (decision 12), so the pilot must save one sanitized post-reply page for the owner to confirm hidden-content parsing (D-027 WARN).
- Why: the manual items are only valuable if the owner can see evidence quickly after the full stop.
- Cost: small to medium (page/tool, docs). Risk: the page must show no leak text. Conflict: none.
