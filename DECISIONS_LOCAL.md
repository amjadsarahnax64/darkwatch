# DECISIONS_LOCAL -- every choice or deviation that is not literally in ../spec/

Add the entry BEFORE acting. Never delete entries; to change a decision add a new entry that supersedes it.
If the spec is silent on something important, also add it to OPEN_QUESTIONS_LOCAL.md and tell the owner. The owner/supervisor answer in supervisor/AUDIT_LOG.md.

Template:
```
### D-001 [YYYY-MM-DD] Phase N -- title
- Choice: what you decided
- Why: reason
- Spec reference: file + section/line, or "spec silent (OPEN_QUESTIONS Q-xxx)"
- Deviation from spec: yes/no (if yes, owner approval needed before the phase can be confirmed)
```

## Entries

### D-001 [2026-10-17] Phase 1 -- reset of stale simulation state
- Choice: overwrote RESUME.md to the true initial state (phase 1, NOT STARTED) and reset phases/02_database_watchlist/REPORT.md to its header line.
- Why: at session start RESUME.md claimed "phase 2 DONE, acceptance PASS" and REPORT.md cited D-003/D-004, but git (one commit), PROGRESS.md (no entries), tags (none) and the tree (no .venv/tools/tests) show no work. Leftovers of a simulation packaged by mistake. Owner informed and instructed the reset in-session.
- Spec reference: CLAUDE.md Law 1 (files are memory); owner instruction 2026-10-17
- Deviation from spec: no

### D-002 [2026-10-17] Phase 1 -- config constants chosen by the builder
- Choice: kill switches are `ENABLE_AUTO_REPLY=False`, `ENABLE_BACKFILL=True`, `ENABLE_LIVE_MONITOR=True` plus flag files `data/KILL_{REPLY,BACKFILL,LIVE}.flag`; delays read 2-5 s, reply 5-15 s (F1). Pilot-time pacing (decision 18) comes in later phases.
- Why: spec gives no names (Q-KILL); constants are not wired yet, wiring and tests come in phases 7-9.
- Spec reference: PHASES.md P1.4 (WORKSPACE CONVENTION), OPEN_QUESTIONS Q-KILL
- Deviation from spec: no

### D-003 [2026-10-17] Phase 1 -- NVIDIA_API_KEY optional in check_env
- Choice: tools/check_env.py requires only SITE_USERNAME and SITE_PASSWORD; NVIDIA_API_KEY is reported as optional (see L-001).
- Why: .env.example says the 8080 proxy may hold the keys.
- Spec reference: 05_BUILD_SEQUENCE step 3 vs .env.example (contradiction), L-001
- Deviation from spec: possible (step 3 lists it); owner answer pending

### D-004 [2026-10-17] Phase 2 -- owner answers after phase 1 confirmation
- Choice: owner confirmed P1.M; NVIDIA_API_KEY optional (L-001 closed, D-003 approved); kill-switch names and default delays approved (L-002 closed, D-002 approved); the 5 phase-1 proposals are NOT applied.
- Why: owner message in session 2026-10-17.
- Spec reference: owner instruction
- Deviation from spec: no

### D-005 [2026-10-17] Phase 2 -- schema choices where doc 03 is silent
- Choice: timestamps are DATETIME columns (ISO text, written by app code); CHECK constraints mirror the enumerations in doc 03; `site_interactions` gets an extra `thread_id` column plus a partial UNIQUE index (site_id, thread_id) WHERE action_type='reply' AND status='success' (never a second successful reply per thread); unique index on leaks(site_id, external_id) and watchlist_terms(term_type, canonical); raw_leaks immutability enforced by DB triggers (scraped columns UPDATE and any DELETE abort); `checkpoints` has no page column (brief says optional); `sites` row for darkforums is created later by the scraper phase; OPEN-2 default kept (all V1 `leaks` columns stay); no extra alerts columns (OPEN-4).
- Why: doc 03 is silent on these; they enforce the stated rules at DB level.
- Spec reference: 03_DATABASE_SCHEMA.md (table definitions, notes); phases/02 BRIEF
- Deviation from spec: no (additions only)

### D-006 [2026-10-17] Phase 2 -- watchlist.yaml construction
- Choice: 116 entries built from seed/watchlist_content_approved.md: each canonical item = one entry (Arabic name, English variants as aliases). Hospitals follow the owner-approved table by governorate; Egyptian pound (mentioned as secondary currency) not included; mobile prefixes 059/056 added as phone_prefix entries with the listed sub-prefixes as aliases; Arabic names for some hospitals (e.g. مستشفى المطلع for Augusta Victoria, المستشفى الوطني نابلس) are my wording. Bank "الاستثمار..." etc as listed; "Palestine Exchange" typed company.
- Why: the source gives tables, not yaml; owner should review names (N2.M0 / P2.M1).
- Spec reference: spec/project_docs/seed/watchlist_content_approved.md
- Deviation from spec: no

### D-007 [2026-10-17] Phase 2 -- raw_leaks REPLACE bypass closed (audit CRITICAL)
- Choice: BEFORE INSERT trigger `raw_leaks_no_replace` aborts when source_post_id already exists; test added. Duplicate inserts now raise (callers dedup first); `INSERT OR IGNORE` also aborts, so use a prior SELECT.
- Why: auditor showed INSERT OR REPLACE overwrote scraped columns without firing the delete trigger.
- Spec reference: 03_DATABASE_SCHEMA raw_leaks; P2.5
- Deviation from spec: no

### D-008 [2026-10-17] Phase 2 -- watchlist alias qualification (owner-approved D-006 review)
- Owner approved D-006 (incl. المطلع with المطران alias; Beit Jala government merged into Al-Hussein) and asked: (1) city-qualify generic English aliases, (2) add full-phrase Arabic aliases, review other categories for the same problem, list changes.
- Changed (owner-requested): Baptist Hospital -> Baptist Hospital Gaza; Holy Family Hospital -> ... Bethlehem; St Joseph Hospital -> ... Jerusalem; Sheikh Zayed Hospital -> ... Ramallah. Added Arabic aliases: مجمع الشفاء الطبي (Shifa), مجمع ناصر الطبي (Nasser), المستشفى المعمداني (Al-Ahli Arab).
- Changed (my review, same problem): Hospitals: Al-Shifa/Shifa Hospital -> ...Gaza; Nasser Hospital -> Nasser Hospital Gaza, Nasser Medical Complex -> ...Khan Yunis; Al-Razi Eye Hospital -> ...Ramallah; Al-Awda -> ...Gaza; Al-Ittihad -> ...Nablus; Princess Alia -> ...Hebron; Red Crescent Maternity -> ...Jerusalem; Al-Zaatari Maternity -> ...Hebron. Ministries: all 16 English aliases now start "Palestinian Ministry of ...". Banks: National Bank/TNB -> "National Bank Palestine" (TNB dropped); Housing Bank, Arab Bank, Cairo Amman Bank, Bank of Jordan, Jordan Ahli Bank -> "... Palestine". Universities: AAUP (collides with the US professors association) -> "Arab American University Jenin"; PPU dropped; Al-Istiqlal University -> "... Jericho". Other: PEX and PMA acronyms dropped; Ooredoo bare alias dropped; Wataniya -> "Wataniya Mobile Palestine"; Hadara -> "Hadara Palestine".
- NOT changed, flagged for owner/phase 8: the Arabic canonical names of ministries (وزارة الصحة...), the Jordanian-bank Arabic names (البنك العربي, بنك الإسكان, بنك الأردن...), حضارة (a bare common Arabic word), جامعة الاستقلال, البنك الوطني: generic across countries. Phase 8 matching must treat them as hints unless context (.ps, +970, Palestinian city) confirms, per the brief's generic-word rule.
- Result: 116 entries, 116 watchlist_terms rows; no entry added or removed.
- Spec reference: owner instruction 2026-10-17; spec/project_docs/seed/watchlist_content_approved.md
- Deviation from spec: no

### D-009 [2026-10-17] Phase 2 -- hint-only watchlist names (owner-approved) and phase 6/8 rules
- Choice: new yaml field `hint_only: true` and column `watchlist_terms.hint_only` (BOOLEAN default 0; init_db adds it to older DB files). It marks the generic canonical NAME only; the entry's qualified aliases (e.g. "Palestinian Ministry of Health", "Arab Bank Palestine") still confirm. 24 entries flagged: the 16 ministries (وزارة ...), البنك العربي, بنك الإسكان, بنك الأردن, البنك الأهلي الأردني, بنك القاهرة عمان, حضارة, جامعة الاستقلال, البنك الوطني. Row count unchanged: 116 yaml items = 116 rows.
- Phase 8 rule (owner): a hint-only match never triggers an automatic reply by itself; the leak goes to the lenient LLM layer (layer b) together with the hint. Hint + a Palestinian context signal (.ps, gov.ps, edu.ps, +970/+972, shekel, a West Bank or Gaza city) = confirmed match. Hint-only leaks are never silently dropped.
- Full names confirmed present after removing the bare acronyms: Palestine Exchange (alias of بورصة فلسطين), Palestine Monetary Authority (alias of سلطة النقد الفلسطينية), Ooredoo Palestine (alias of أوريدو فلسطين); test added.
- Phase 2 owner answers: thread_id + unique successful-reply index approved; checkpoints stays key/value, store the page in the value (e.g. key "backfill_list_last_page"). Phase 6 rule (owner): use INSERT OR IGNORE and check cursor.rowcount (not SELECT-then-INSERT), so Backfill and Live Monitor cannot race. To support it the raw_leaks trigger now does RAISE(IGNORE) instead of RAISE(ABORT): a duplicate source_post_id (plain, OR IGNORE or OR REPLACE) is skipped with rowcount 0 and the original row stays untouched. This supersedes the abort behaviour of D-007; tests updated.
- Spec reference: owner instruction 2026-10-17
- Deviation from spec: no

### D-010 [2026-10-17] Phase 3 -- safety layer design choices
- Choice: limiter reserves its slot inside a short BEGIN EXCLUSIVE (slot = max(now, last+random delay of the NEW request's kind)), commits, then sleeps outside the lock; first request after a long idle goes immediately; `configure(data_dir, scale)` with scale from env ACCEPT_DELAY_SCALE only in the acceptance hook. Detector: 403/429 block on the 3rd consecutive (more than twice), any other status resets the streak; login redirect = block only when logged_in is True and the requested URL was not itself the login page; block-text and CAPTCHA regexes are narrow (phrases, script names) to avoid tripping ordinary UI. handle_block order: BLOCKED.flag first (first line `source=mock|real` from the host), banner, alerts(system_block, critical) if a db is given, then Discord; each step isolated. Discord message text is a plain one-liner (format deferred by owner); webhook only from DISCORD_WEBHOOK_URL.
- Why: PHASES phase 3 notes and 02_TARGET_SITE block section; spec silent on exact patterns.
- Spec reference: 02_TARGET_SITE_darkforums.md "Block Detection"; phases/03 BRIEF
- Deviation from spec: no

### D-011 [2026-10-17] Phase 3 -- detector hardening after audit (no owner answer yet; assumed defaults, owner may change)
- Choice: (1) CAPTCHA detection looks at markup only (script/iframe src, widget classes, captcha image/input fields), never at post text; challenge/block wording (verify you are human, Just a moment, Checking your browser, DDoS-Guard, Attention Required, Error 1020, Too many requests, explicit ban/suspension text) is searched only in <title>/<h1>/<h2> or in pages whose visible text is <= 1500 chars. (2) Login-redirect regex tightened to /login, /login.php, action=login, /signin as a whole path segment (so /login-help-thread does not match). (3) Besides "3 consecutive 403/429", a sliding window blocks when 5 of the last 10 responses are 403/429 (alternating 403/200). (4) handle_block prints the banner first and still alerts if the flag cannot be written, then re-raises the OSError. (5) A login page that loads a real recaptcha/hcaptcha/turnstile script IS a block, per the spec text (CAPTCHA scripts = real CAPTCHA).
- Not changed: streak is per process (not shared); a read right after a reply is spaced by the read delay only (2-5 s) because the limiter table holds one timestamp; revisit when phase 5/9 wire fetch_page and reply.
- Why: audit concerns (ordinary pages halting the system; missed Cloudflare/DDoS-Guard/image captcha).
- Spec reference: 02_TARGET_SITE_darkforums.md "Block Detection"; audit log phase 3
- Deviation from spec: no (window rule and Cloudflare/DDoS-Guard/"too many requests" are additions; owner to confirm)

### D-012 [2026-10-17] Phase 3 -- Discord alert format and no-leak rule (owner instruction for P3.M1)
- Choice: fixed one-line format `[DarkWatch][SEVERITY] event | k=v | ... | time=YYYY-MM-DD HH:MM:SSZ` (UTC), operational alerts only, no leak content. Block alert: `[DarkWatch][CRITICAL] block detected | site=darkforums | source=mock|real | reason=<code> | time=...`. send_alert sends the text as given (no prefix). Failures log/return only the exception class name or `HTTP <code>`, never str(exc) or the URL (requests exceptions embed the full webhook URL); test added. tools/test_discord.py replaced by tools/send_test_alert.py (prints only OK/FAILED + detail, sends "DarkWatch test alert - ignore", does not touch BLOCKED.flag).
- Why: owner instruction 2026-10-17; webhook token must not leak into logs.
- Spec reference: 02_TARGET_SITE (message format deferred by the owner); owner instruction
- Deviation from spec: no

### D-013 [2026-10-17] Phase 4 -- owner instruction: keep the original chain, configurable; model comparison
- Choice: owner said keep the ORIGINAL chain order of 04_LLM_MODELS.md (ultra, super-120b, lightning-30b, gpt-oss-20b), do NOT put the vl model first; chain and primary configurable: env DARKWATCH_LLM_CHAIN (comma list, first = primary), default = original chain, in core/config.py (llm_text_chain). Proxy URL from LLM_PROXY_URL (default http://127.0.0.1:8080/v1). nvidia/nemotron-3.5-super-vl-120b-a12b is only a probe/compare candidate (tools/test_models.py, tools/compare_models.py), not part of the chain. Owner's "continue with phase 4" is taken as the go-ahead for phase 4; the D-011 answer is still pending (current detector behaviour = option 1 stays).
- Client design: call_llm(model, messages, ...) has no default model; requested model first (3 attempts, backoff 2**n + jitter), then the rest of the chain in order; model_health (table model_health in darkwatch.db, fail-open, thresholds PROPOSED per OPEN-8: 404 2/30min, 402 3/30min, 429 2/60s, 5xx|timeout|connection 3/2min, other 5/5min) skips dead models; empty/unexpected-shape replies are not charged to health; LLMUnavailableError only when the chain is exhausted.
- Spec reference: 04_LLM_MODELS.md; owner instruction 2026-10-17
- Deviation from spec: no

### D-014 [2026-10-17] Phase 4 -- audit follow-ups
- Choice: 404 (not_found) and 402 (payment) skip the remaining retries and go straight to the next model (still charged to model_health); test added. DARKWATCH_MODEL_HEALTH_DB is NOT read by the main client: it names the agents' separate health file (04_LLM_MODELS), the main client keeps model_health in darkwatch.db. When every model is in cooldown call_llm raises LLMUnavailableError at once (fail toward caution).
- Open for owner: confirm the proposed model_health thresholds (D-013).
- Spec reference: 04_LLM_MODELS.md; audit log phase 4
- Deviation from spec: no

### D-015 [2026-10-17] Phase 4 -- OWNER DECISION: active text chain = models that returned 200 (supersedes D-013's default chain; overrides the order in 04_LLM_MODELS.md for now)
- Active default chain: 1) nvidia/nemotron-3-super-120b-a12b (200, 0.86 s in the owner's test), 2) openai/gpt-oss-20b (200, 0.53 s).
- Standby/disabled (kept in config, not deleted): nvidia/nemotron-3-ultra-550b-a55b (503 in the owner's test, 200 earlier), nvidia/nemotron-3.5-lightning-30b-a3b (timed out at 60 s), nvidia/nemotron-3.5-super-vl-120b-a12b (500, not used).
- Implementation: core/config.py has LLM_KNOWN_MODELS (original order ultra, super, lightning, gpt-oss, then vl), LLM_ACTIVE_CHAIN_DEFAULT, llm_text_chain() and llm_standby_models(). Order, primary and the enabled/disabled state come from env DARKWATCH_LLM_CHAIN (comma list = the active chain; any known model listed there is re-enabled, no code change); standby = known models not in it. call_llm walks only the active chain; model_health/circuit breaker unchanged; LLMUnavailableError only when the active chain is exhausted. tools/test_models.py and tools/compare_models.py call only the active models by default, flag --include-standby adds the standby ones. .env.example documents DARKWATCH_LLM_CHAIN.
- Acceptance note: P4.4 expects the original four models in order in a config file (satisfied by LLM_KNOWN_MODELS) and P4.5 expects the first call to go to the ultra model: the llm_failure_probe hook therefore runs the real client on the original 4-model chain (LLM_KNOWN_MODELS[:4]) while the production default is the smaller active chain. Owner to be aware: the default now differs from what P4.4/P4.5 describe.
- Real results today through 127.0.0.1:8080 (client only): tools/test_models: super-120b HTTP 200 1.0 s OK; gpt-oss-20b HTTP 200 1.4 s OK. call_llm real call: both OK (1.0 s, 1.5 s).
- Spec reference: owner instruction 2026-10-17; 04_LLM_MODELS.md
- Deviation from spec: yes (default chain differs from the original; owner decided)

### D-016 [2026-10-17] Owner answers after phase 4 and defaults applied
- D-011 APPROVED by the owner, option 1 (spec rules + 5-of-last-10 window for 403/429, extra block pages incl. Cloudflare "Just a moment", "Too many requests", plain image CAPTCHA; ban/challenge text only in title/h1/h2/short pages). P3.M2 confirmed by the owner: phase 3 is done. The phase-3-done tag exists (re-created at 8b6ec60's successor commit earlier); the owner decides whether to delete and re-create it.
- model_health thresholds (D-013): reversible, so the recommended option is applied by default: keep the proposed values (404: 2 strikes/30 min, 402: 3/30 min, 429: 2/60 s, 5xx|timeout|connection: 3/2 min, other: 5/5 min). Change = edit POLICY in core/model_health.py.
- L-003 (raw leak text to gpt-oss-20b): HARD TO UNDO once real text is sent, so NOT decided by me. Nothing real is sent before phase 8 (only synthetic samples so far); stays open in OPEN_QUESTIONS_LOCAL.
- P4.M2: only the owner can confirm; still pending.

### D-017 [2026-10-17] Owner decisions: L-003 allow-list for real leak text; thresholds; P4.M2; tags
- model_health thresholds: option A (as applied in D-016), confirmed. P4.M2: phase 4 CONFIRMED by the owner.
- L-003 -> option B (HARD to undo, decided by the owner): real leak text may go ONLY to models on an explicit allow-list (currently nvidia/nemotron-3-super-120b-a12b). openai/gpt-oss-20b stays in the chain for synthetic / non-sensitive text only. To implement when phase 8 is reached: an `allow_fallback_models`-style setting (env/config, default = only the allow-list) that call_llm enforces for calls marked as carrying real leak text; if the allow-listed model is down for real leak text, call_llm raises LLMUnavailableError and the item is re-queued (never sent to another model). Until phase 8 nothing real is sent anywhere. Open item for phase 8: how a call is marked "real leak text" (parameter on call_llm).
- Tags: the owner deleted phase-3-done himself and said NOT to re-create it at HEAD (HEAD includes phase 4 code). phase-3-done was intentionally not re-created; phase 4 is tagged with scripts/tag_phase.sh 4.
- Spec reference: owner instruction 2026-10-17
- Deviation from spec: no

### D-018 [2026-10-17] Tags: phase-3-done re-created by the owner; phase-4-done re-tagged
- The owner re-created phase-3-done himself with `git tag -a` on 6eb2a9b (the real phase 3 final commit, not HEAD), and deleted the old phase-4-done. This supersedes the "intentionally not re-created" note of D-017: the builder did not create or delete any tag. phase-4-done was then created by scripts/tag_phase.sh 4 on the clean HEAD (which includes D-015 to D-017).
- Why: G7 needs the tags in order; the earlier phase-4-done pointed before the D-015 changes.
- Deviation from spec: no

### D-019 [2026-10-17] Phase 5 -- site access design (defaults applied, all reversible)
- fetch_page (core/fetch.py) is the single site-access function: BLOCKED.flag startup guard -> real-site guard -> reply kill switch -> rate limiter wait_turn -> request -> block detector (BlockMonitor) on the response. GET uses a Playwright page with a context route handler (route.fetch(max_redirects=0), every Location re-checked, images/media/fonts aborted, external non-document sub-resources aborted silently, only navigations raise RealSiteRefused); POST uses the context API request with manual hop checking (max 5 hops). A reusable BrowserSession class holds the browser (so fetch_page stays the only def of that name).
- core/site_guard.py: loopback decided by urlparse().hostname + ipaddress.is_loopback (+ "localhost"); non-loopback allowed only with data/PILOT_GATE_OPEN.flag and no data/PILOT_DONE.flag (gate closes after the pilot), or sample-capture mode (host == SITE_REAL_BASE_URL host, GET, login POST only if allowed). SITE_BASE_URL stays the mock constant; tested that the env var is ignored.
- Replies: kind='reply' is refused (SwitchOff) while ENABLE_AUTO_REPLY is False or data/KILL_REPLY.flag exists (config.reply_allowed()). Login POST uses kind='read' pacing.
- auth.py: MAX_LOGIN_ATTEMPTS = 3 for transient failures only (network/timeout/5xx, backoff 2 s, 4 s). Wrong credentials, 2FA and any unexpected page stop at once with LoginNeedsManual (no retry: repeated bad passwords could lock the account) plus alerts(script_stopped, critical) and Discord; CAPTCHA goes through the block detector (BLOCKED.flag + alerts + Discord). session_expired is recorded in alerts but NOT sent to Discord (Discord = operational emergencies only). "Check the account works first" is read as: the health check runs before any re-login, and a block/CAPTCHA aborts instead of retrying.
- Selectors/paths in config/darkforums_selectors.yaml (mock defaults; real values only after the phase-6 samples). Mock forum: tests/mock_forum/server.py (Flask, 127.0.0.1:8765, modes 403/429/captcha/cloudflare/twofactor, test-only /__mock/control). login_manual.py and verify_session.py in scripts/; login_manual refuses real hosts via the guard. No contact with the real site in this phase.
- Spec reference: phases/05 BRIEF notes; 02_TARGET_SITE; owner decisions 9, 14
- Deviation from spec: no

### D-020 [2026-10-17] Phase 5 -- audit fixes (CRITICAL C1 and concerns)
- C1 (CRITICAL, fixed): the guard (Python urlparse) and Chromium/Playwright API client (WHATWG) disagreed on `\` and userinfo, so `http://evil\@127.0.0.1/` passed the guard for POSTs. site_guard.check_url_allowed now rejects any URL containing backslash, whitespace/control characters or userinfo ('@' in the authority) before parsing; tests cover GET, POST and redirect hops and assert the mock saw no request.
- Concerns fixed: browser context uses service_workers="block" and intercepts WebSockets (route_web_socket with a handler that never connects to a server); the session file is chmod 600; login_manual now runs wait_turn and the block detector for its protected-page check; auth.login no longer retries on RealSiteRefused.
- Spec reference: audit log phase 5
- Deviation from spec: no

### D-021 [2026-10-17] Phase 6 -- sample capture tool and pre-flight (owner: wait for "go" before the first real request)
- Owner confirmed phase 5 (P5.M1, P5.M2, P5.M3). Owner instruction: before the first real request in phase 6 give a pre-flight and WAIT for "go"; any block or 403/429 = full stop + Discord, no retry on my own.
- tools/capture_samples.py is the only phase-6 code that may touch the real site. Without --go it only prints the plan. Strict block detection: BlockDetector(status_streak_limit=0) so the FIRST 403/429 blocks (the normal rule stays "more than twice" everywhere else). Hard cap MAX_PAGES = 6 requests including the single login POST; planned 5. Login form fields are read from the real login page (never guessed); an unexpected extra field, 2FA, rejected credentials, a login redirect after the POST, or a missing thread link => CaptureStop, nothing retried.
- Raw HTML: data/raw_html/ (gitignored, dir 700, files 600), deleted with --purge-raw after the fixtures are verified. Only sanitised copies (tools/sanitize_html.py: tokens/my_post_key, username, inline scripts, comments, emails, IPs, long text nodes, thread titles, foreign-host links) go to tests/fixtures/real_html/ (tracked); a leftover-secret scan runs before each write. Thread URL slugs are kept in hrefs (parsers need the pattern); owner may ask for slug masking.
- Spec reference: PILOT_GATE.md exception, phases/06 BRIEF "Real HTML samples", owner decisions 12/14
- Deviation from spec: no

### D-022 [2026-10-17] Phase 6 -- owner GO for the sample capture, with conditions
- Owner said GO with conditions: (1) nothing under tests/fixtures/real_html/ is committed automatically; sanitised files stay UNTRACKED (excluded locally via .git/info/exclude, not .gitignore) until the owner says commit; the owner gets the file list and a sanitisation report; titles, post bodies, authors, company names, emails, IPs, links and real-looking numbers become neutral placeholders, only structure/tag/class/id/attribute names stay. (2) raw HTML only in data/raw_html/ (gitignored); never print page text or credentials. (3) stop at the first block signal, no retry, report. (4) afterwards report pages obtained, whether login worked, differences from the mock.
- Sanitizer rewritten for this policy: text nodes kept only if all words are generic UI/calendar vocabulary (digit runs of 3+ masked with 7), otherwise placeholder; attribute values other than structural ones (class, id, name, type, rel...) become REDACTED; URLs keep only structural words (query keys, extensions, vocabulary, words repeated in 5+ URLs), numbers mapped to fake numbers of the same length (consistent across files); foreign-host links replaced; script/link hosts kept (needed for block-detector fixtures) and listed in the report. SANITIZATION_REPORT.txt (counts and kept vocabulary only, never replaced values) is written next to the fixtures.
- Spec reference: owner decision 12/14, PILOT_GATE.md exception, owner message 2026-10-17
- Deviation from spec: no

### D-023 [2026-10-17] Phase 6 -- real sample capture done (owner GO, D-022)
- Result: 4 real pages + 1 login POST (5 requests, cap 6), no 403/429/CAPTCHA/Cloudflare challenge, no BLOCKED.flag, lock released. Real login worked (no 2FA). Files (sanitised, UNTRACKED via .git/info/exclude): tests/fixtures/real_html/{login_page,list_page_anonymous,list_page,thread_before_reply}.html + SANITIZATION_REPORT.txt; raw in data/raw_html/ (700/600, gitignored) kept until the owner reviews. Session saved to SESSION_STORAGE_PATH (600).
- First pass of the sanitizer kept slug words repeated in many thread URLs (company-like words); fixed (URL words now only fixed structural vocabulary or query keys) and the fixtures were rebuilt offline from the raw files with `capture_samples.py --resanitize` (no extra request).
- Spec reference: owner decisions 12/14, D-022
- Deviation from spec: no

### D-024 [2026-10-17] Phase 6 -- extra thread capture (request 6 of 6), owner GO
- Owner answers: do not commit tests/fixtures/real_html/ until told; fetch ONE more regular leak thread (request 6 of 6), no reply, no link, no download, strict stop-at-first-block, raw only in data/raw_html/, no titles/text in console or report (structure only); keep the date format dd-mm-yy, hh:mm AM/PM as is (parser + test); then write the parsers against the REAL structure and update the mock to match it, old mock tests must keep passing; show the phase 6 manual checklist before finishing.
- Finding: the first thread captured earlier (an admin archive thread) was NOT a list row: the first-thread-link rule picked a link from outside the rows. The real list has 20 regular `tr.inline_row` rows (no sticky rows on that page). New rule: first `tr.inline_row` that carries `.rf_tprefix`, link in `span[id^=tid_] a`.
- Total real-request cap is now persisted (data/capture_request_count.txt, gitignored): 5 used, this run is the 6th; further requests are refused by the tool.
- Spec reference: owner message 2026-10-17, D-022/D-023
- Deviation from spec: no

### D-025 [2026-10-17] Phase 6 -- extra thread captured; parsers built on the REAL structure
- Request 6 of 6 done (a regular leak thread picked from the saved raw list page: first tr.inline_row with a prefix badge). No block, lock released, total request counter = 6 (further capture requests are refused by the tool). That thread has ONE post with an image, bold labels and two code blocks and NO hidden-content / reply-to-unlock placeholder (no markup with hide/unlock/locked/react wording was found; only script text matched the keyword scan). The reply form is the standard MyBB one on the page: form action `newreply.php?tid=<tid>&processed=1` (method post) with hidden fields my_post_key, subject, action, posthash, quoted_ids, lastpost id, from_page, tid, method, a `message` textarea, a submit and `previewpost`. Real hidden-content markup is therefore UNKNOWN: selectors.hidden_content_css is empty and every thread stays hidden_content_status 'pending' (fail toward caution); to be filled when a locked thread is seen (phase 9, owner can supply one).
- Real structure used (from the sanitised fixtures): list = `tr.inline_row` with cells status | subject(colspan 3) | replies | views | last post; `span[id^=tid_] > a` (tid + link `Thread-<slug>`), `span.rf_tprefix`, `span.author a`, `span.forum-display__thread-date`; pagination `span.pages` "Pages (N):", `span.pagination_current`, `a.pagination_page/last/next` (`Forum-Databases?page=N`). Thread = `.thread-info__name` (prefix + title), `div.post.classic#post_<pid>` (10 posts per page), `.post_user-profile a`, `.post_date span[title]`, `.post_body#pid_<pid>` (img.mycode_img, span.mycode_b, div.codeblock), the newreply form for the tid. source_post_id = `t-<tid>`.
- Dates: `dd-mm-yy, hh:mm AM/PM` (kept, owner), plus `Today|Yesterday, hh:mm AM/PM` and `N minutes|hours|days ago`; naive site-time datetimes, None when unrecognised (adapters/darkforums/dates.py, tests incl. 12 AM/PM edge cases).
- Storage: INSERT OR IGNORE INTO raw_leaks + cursor.rowcount (owner rule); raw columns never updated; leaks.images_json added (+migration) for image URLs (never downloaded, no leak_images rows yet); links recorded as text rows through LinkAgent's insert_discovered_link loaded BY PATH (core/agent_db.py), never opened; same-content-different-post-id is stored and flagged (content_duplicate_of). Mock updated with routes in the real structure (`/Forum-Databases`, `/Thread-Synthetic-<n>`) and committed real-like fixtures tests/fixtures/real_like/ (a test keeps them identical to the mock renderers); old mock routes and tests unchanged. Tests on the real sanitised pages are skipped when those untracked fixtures are absent.
- Spec reference: owner message 2026-10-17; phases/06 BRIEF
- Deviation from spec: no

### D-026 [2026-10-17] Phase 6 -- audit follow-ups
- No CRITICAL. Fixed: (1) the 6-request cap is a TOTAL over all capture runs and is now checked and persisted BEFORE every request (GET and the login POST), so blocked/failed runs count; the counter file already reads 6, so `capture_samples.py --go` can no longer contact the site at all (tests cover blocked-run counting and the exhausted budget). (2) Sanitizer: path slugs (`Thread-<slug>`) keep only the first word (+ database/databases); `User-<name>` becomes `User-x`; script/link URLs keep scheme+host only (path -> /x); fixtures rebuilt offline from raw. Remaining residue by design: the generic words "DATABASE"/"Database" (category prefix) in some slugs. (3) store_thread: the duplicate path now enqueues missing links if a crash left a leak without any (idempotent: only when the leak has no leak_links rows). (4) Dates: the 12-hour clock is strict (hour 1-12, so "13:00 PM" is None).
- Kept as is, noted for phase 7: store_thread and parse_thread_page can raise, so the Backfill/Live loop must wrap them per item (one bad thread never stops a batch).
- Raw HTML in data/raw_html/ NOT purged: deletion cannot be undone (the request budget is used up), so the owner decides; recommendation: purge after the owner has reviewed and approved the sanitised fixtures.
- Spec reference: audit log phase 6
- Deviation from spec: no

### D-027 [2026-10-17] Phase 6 confirmed; raw HTML purged; hidden-content decision (option C is FINAL)
- Owner confirmed phase 6 (P6.M2) after reviewing the rebuilt sanitised fixtures (only generic UI vocabulary, no names or titles, nothing tracked). Fixtures stay UNTRACKED until the owner says otherwise (later decision whether to commit them).
- data/raw_html/ was deleted with `capture_samples.py --purge-raw` (0 files left). The real-request counter stays at 6/6, so the capture tool can no longer contact the site; the raw pages cannot be recreated (re-sanitising is no longer possible, the current fixtures are final unless a new capture is allowed).
- Owner check tool for P6.M1: `.venv/bin/python tools/check_fixtures.py` (offline, prints counts and field names only). Result today: list 20 threads, 0 errors; thread_leak_unlock: 1 post, 1 image, 2 code blocks; hidden_content_status pending.
- HIDDEN-CONTENT DECISION (owner, FINAL, option C): the real hidden-content / reply-to-unlock markup stays unknown until a locked thread is seen in phase 9 / the pilot. FAIL CLOSED: in phase 9, if the hidden-content structure is not known (selectors.hidden_content_css empty or the reveal page cannot be recognised), the system NEVER replies automatically; it records the thread as needing manual attention, alerts the owner (dashboard alert, no Discord unless it is an operational emergency) and waits. Phase 9 must implement and test this guard (reply refused while the structure is unknown).
- Spec reference: owner message 2026-10-17; D-025
- Deviation from spec: no

### D-028 [2026-10-17] Phase 7 -- backfill design (defaults applied, reversible)
- core/backfill.py run_backfill(conn, site_id, list_source, thread_source, max_pages, should_stop): resumes at checkpoint `backfill_list_last_page` + 1 (written after EVERY completed page, in the main DB checkpoints table, plain key/value); page count is read from each list page (never hard-coded, may grow between runs); if it cannot be read the run stops with page_count_unknown (never guessed). Threads already in raw_leaks are not fetched again (their leaks.last_seen_at is touched); a new thread goes through dedup.store_thread (INSERT OR IGNORE + rowcount). A bad thread is recorded in the run result (page, id, exception class) and skipped; a failed page (exception, or a list page with zero thread rows = selector drift/empty) is recorded under checkpoint `backfill_failed_pages`, the checkpoint moves on, and the NEXT run retries failed pages first. BlockedError / RealSiteRefused stop everything (scrape_runs.status halted_block; the unfinished page is not marked done); kill switch (ENABLE_BACKFILL False or data/KILL_BACKFILL.flag) and SIGINT/SIGTERM stop cleanly after the current thread. A `scrape_runs` row (mode backfill_list) records counts and the first 50 errors.
- tools/run_backfill.py: manual start only (`--start` required, no cron/systemd), defaults to the local mock, refuses a real host unless the guard allows it (pilot gate), prints counts only. Scaled delays (ACCEPT_DELAY_SCALE) are honoured ONLY for loopback hosts. Production sources use fetch_page (guard, limiter, block detector) with the saved session and logged_in=True: if the session expires mid-run the detector treats the login redirect as a block and halts (fail closed; the owner re-logs in and restarts, the checkpoint resumes). Overlap on resume is 0 pages: new posts push older threads to higher pages, so nothing is skipped; threads bumped to page 1 are the Live Monitor's job (phase 12).
- Pacing estimate for a real run: 1 list page + 20 threads = 21 reads per page at 2-5 s each, about 75 s per page, about 11 hours for a 535-page forum; the owner decided the full real backfill is NOT run before the pilot review (decision 13), so phase 7 makes NO real request.
- Spec reference: 05_BUILD_SEQUENCE step 14; phases/07 BRIEF; owner decisions 13, 18
- Deviation from spec: no

### D-029 [2026-10-17] Phase 7 -- audit follow-ups (CRITICAL-1 and concerns)
- CRITICAL-1 (fixed): with the page count unknown a run where every list page fails never ended and moved the checkpoint past unread pages. Now: a failed page when the page count is still unknown stops the run at once (fail closed, scrape_runs 'failed'), and 3 consecutive page failures stop it (`too_many_page_failures`, MAX_CONSECUTIVE_PAGE_FAILURES); the checkpoint is never advanced past a page that was not read in the first-page-unknown case.
- CONCERN-1 (fixed): on every resume (checkpoint > 0) page 1 is read first (newest threads + current page count), then last+1; a finished backfill or a shrunken forum ends without walking past the last page. Resume overlap is therefore exactly 1 page (page 1), which the acceptance hook allows.
- CONCERN-2 (fixed): failed threads are kept in checkpoint `backfill_failed_threads` ({id, tid, url, title, page, attempts}, cap 500) and retried at the start of the next runs; after MAX_THREAD_ATTEMPTS = 3 total attempts they are left listed but no longer fetched; a thread is attempted at most once per run.
- CONCERN-3 (noted): the hook's "GET only" evidence is structural: run_backfill has no way to issue a request, only the injected read-only sources do (production sources call fetch_page with the default GET); the real-page evidence is tests/test_backfill.py::test_tool_kill_and_resume_on_mock (mock log shows only GET).
- CONCERN-4 (fixed): a second SIGINT/SIGTERM raises KeyboardInterrupt (hard stop); the tool takes --data-dir (guard, BLOCKED.flag) and a test proves it refuses while BLOCKED.flag exists.
- Spec reference: audit log phase 7
- Deviation from spec: no

### D-030 [2026-10-17] Phase 7 confirmed (N7.M1, P7.M2). OWNER CORRECTION of decision 15 for backfilled leaks (supersedes proposal P7-E)
- The owner REJECTED "archive only for all backfill leaks": old leaks that concern our cases are still important and replying is how hidden content is unlocked. Rules (binding for phases 8, 9, 12, 13):
  1. Backfill leaks go through the SAME analysis, geo labels and reply filter as live leaks. If confirmed (watchlist alias match) or labelled `palestine` they are queued for reply like any other.
  2. Backfill leaks that are not relevant, ambiguous or hint-only are ARCHIVED with no reply (status skipped_low_interest, origin kept as 'backfill'; the owner's label "archive_no_reply" is represented by origin='backfill' + hidden_content_status='skipped_low_interest'). My reading, to be corrected by the owner if wrong: for BACKFILL an `israel_only` label also counts as "not relevant" and is archived (decision 16's israel_only reply stays for LIVE leaks).
  3. Replies use the same pacing limits (20/hour, 120/day, pauses, first-hour ramp; decision 18) and any block means full stop. Queue priority: new leaks from the Live Monitor first, then relevant backfill leaks, oldest last.
  4. Any real backfill starts only after the pilot, with a 20-page trial first (`run_backfill.py --max-pages 20`).
- Implementation (phase 8/9): leaks.origin ('live'|'backfill', default 'live') set by the store call (backfill passes 'backfill'); the reply filter takes `origin` and applies rule 2; the reply queue is ordered live first, then backfill by newest published first (oldest last); tests: relevant old leak is queued, irrelevant/ambiguous/hint-only old leak is archived, priority order. OWNER_DECISIONS_2026-10-08.md is read-only for the builder, so this entry is where decision 15 is amended.
- Spec reference: owner message 2026-10-17; OWNER_DECISIONS 15, 16, 18
- Deviation from spec: yes (narrows/amends decision 15 for backfilled leaks; owner decided)

### D-031 [2026-10-17] Phase 8 -- preliminary analysis, geo and reply filter (defaults applied, reversible)
- Modules: core/geo.py (named constants PALESTINE_MIN_CONFIDENCE 0.70 / ISRAEL_ONLY_MAX_PALESTINE 0.30, classify_geo), core/context_signals.py (.ps, gov.ps/edu.ps, +970/+972, 059/056 mobiles, shekel, West Bank, Gaza, Palestinian cities; Israel signals are a separate category), core/watchlist.py (token-boundary matching on normalized text: alias or name = confirmed for company|bank|university|hospital|government|telecom only; domain|phone_prefix|currency|keyword|city|israel_signal never confirm; hint_only names = hints, promoted to confirmed when a Palestinian context signal is present (D-009); fuzzy rapidfuzz >= 85 on terms of 5+ chars against same-width token windows = HINT only), core/leak_analyzer.py (one LLM call per leak, prompt treats the post as DATA between <<<POST ... POST>>> markers and a closing marker inside the post is neutralised; strict JSON validation: confidence/flags/reply_interest are mandatory and never guessed, severity_score is soft (clamped or empty); israel_signal_flag = model flag OR an explicit Israel mention found by code; writes leak_analysis + silent geo_ambiguous_log, never raw_leaks; no Discord), core/reply_filter.py (layers + origin rule + queue order).
- Reply decision: a) confirmed watchlist match -> queued (layer a_confirmed, independent of the LLM); b) geo palestine -> queued (b_palestine); live israel_only -> queued (c_israel_only, decision 16); live ambiguous geo / any hint / reply_interest high|medium -> queued (b_lenient, biased toward replying); everything else -> skipped_low_interest. BACKFILL (D-030): only a) and palestine are queued; not relevant, ambiguous, hint-only and israel_only are archived without reply. Only leaks still 'pending' are decided. Queue order (reply_queue): live first, then backfill; inside each a_confirmed, b_palestine, b_lenient, c_israel_only; backfill newest published first (oldest last). New columns leaks.origin ('live'|'backfill', set by the store call; the backfill passes 'backfill') and leaks.reply_layer, with migration.
- Failure handling: an invalid answer = item failed (recorded, leak stays 'pending'/un-analysed); LLMUnavailableError = leak stays un-analysed (re-queued for the next run); 3 outages in a row stop the batch (`llm_unavailable`), nothing is lost.
- D-017 implemented: call_llm(sensitive=True) is the DEFAULT; sensitive calls use only models of the allow-list (config.llm_sensitive_allowlist(), default nvidia/nemotron-3-super-120b-a12b, env DARKWATCH_LLM_SENSITIVE_ALLOW); if none can answer: LLMUnavailableError, never another model (tests incl. "allow-listed model down -> gpt-oss never contacted"). The analyzer always calls with sensitive=True. Synthetic/tooling code (hook, tests) passes sensitive=False.
- All phase 8 tests use SYNTHETIC leaks only (invented text; fake LLM). One manual check on invented leaks through the real proxy: `.venv/bin/python tools/run_analysis.py --demo-synthetic` (temp DB). Result today: palestinian -> palestine 0.96 queued; israeli only -> israel_only queued (live); an invented "ambiguous" sample was rated israel_only 0.20 by the model; unrelated -> not_applicable archived; confirmed alias -> queued a_confirmed; old backfill palestinian -> queued.
- Spec reference: 05 step 15; phases/08 BRIEF notes; OWNER_DECISIONS 15, 16; D-009, D-017, D-030
- Deviation from spec: no

### D-032 [2026-10-17] OWNER CLARIFICATION of D-030: backfill = the SAME reply-filter outcome as live (supersedes D-030 point 2 and D-031's backfill branch)
- Owner: backfill leaks must follow the EXACT same reply-filter outcome as live leaks. `queued` means it can be replied to (including whatever the live rule says for israel_only); not queued means archive_no_reply (stored here as hidden_content_status = skipped_low_interest). The ONLY backfill differences: lower priority than live leaks in the reply queue (then oldest last), and a real backfill starts only after the pilot, with a 20-page trial first (`run_backfill.py --max-pages 20`). No other backfill-specific restriction.
- My earlier D-030 point 2 was WRONG where it archived backfill israel_only / ambiguous / hint-only / lenient picks; that reading is withdrawn. Code fixed: reply_filter.decide() no longer takes the origin; core/leak_analyzer.py calls it without origin; origin only feeds reply_queue() ordering (live first, then backfill newest first). Test replaced: test_backfill_leaks_get_exactly_the_same_outcome_as_live_leaks runs the same seven synthetic leaks as live and as backfill and asserts identical (status, layer) lists. The queue-priority test is unchanged.
- Spec reference: owner message 2026-10-17; D-030
- Deviation from spec: no

### D-033 [2026-10-17] Phase 8 -- audit follow-ups (no CRITICAL)
- Fixed: (1) generic Arabic names no longer auto-confirm: hint_only added to جوال (the brand alias "Jawwal" still confirms), الجامعة الأهلية, مستشفى الاتحاد, مستشفى العودة, مستشفى الشيخ زايد, مستشفى الرازي للعيون (the project brief also names "جوال" as a generic word that alone never confirms); watchlist re-seeded, still 116 rows. (2) Watchlist/context matching runs on at most MAX_MATCH_CHARS = 20000 characters (the prompt keeps its own 6000-character cap). (3) parse_analysis raises only AnalysisFailed (NaN/inf/huge numbers included); severity_score stays a soft field (NaN/inf/non-numbers -> empty). (4) A leak whose answers are unusable is retried at most MAX_ANALYSIS_ATTEMPTS = 3 times (counter in checkpoints analysis_failed:<id>), then skipped and reported as gave_up. (5) Arabic one-letter clitics و ف ب ل ك in front of an Arabic term are accepted ("ببنك فلسطين" confirms), right-hand token boundary kept. (6) call_llm treats only an explicit sensitive=False as synthetic; 0/None/"" stay sensitive.
- Not changed, for the owner: (a) the Palestinian context signals are loose by D-009's own definition (+972 is also Israel's code, shekel/NIS, Jerusalem, any *.ps), so a hint-only generic name plus one of them counts as confirmed; (b) the allow-list is enforced by the client; if proxy 8080 itself substitutes models on failure (unknown to me) the client cannot guarantee D-017; (c) the migrated `origin` column has no CHECK constraint (SQLite cannot add one) and old rows default to 'live' (only mock data exists so far).
- Spec reference: audit log phase 8
- Deviation from spec: no

### D-034 [2026-10-17] Phase 8 confirmed (N8.MC, P8.M2). Owner decisions: strong signals (updates D-009), model check (P8-C); phase 9 rules
- Palestinian context signals split (updates D-009): STRONG = a `.ps` domain (gov.ps / edu.ps included) or a +970 / 00970 number. WEAK (LLM context only) = +972, 059/056 mobiles, shekel/NIS, West Bank, Gaza, Palestinian cities incl. Jerusalem. A hint-only (generic) watchlist name becomes CONFIRMED only with a STRONG signal. Without one the leak is ambiguous: it stays visible as a hint, a silent geo_ambiguous_log row (source reply_decision, names of the generic entries only) is written for review, it is stored and analysed (never silently dropped) and the generic-name evidence NEVER triggers an automatic reply: reply_filter.decide() archives it unless there is independent evidence (confirmed alias, the model's palestine label, or the live israel_only rule). Fuzzy-only hints keep the lenient behaviour of D-031. Known limitation: the `.ps` pattern also matches a bare `name.ps` file name (PostScript); accepted.
- P8-C (D-017, detection after the fact): the real transport now returns (text, model reported by the proxy). For real leak text (sensitive) a reported model that is not on the allow-list => ModelMismatchError (a LLMUnavailableError): the answer is discarded, no retry, no fallback, a warning with model names only is logged, the analyzer leaves the leak un-analysed (re-queued). A proxy that reports no model cannot be checked (documented limit); synthetic text is not checked. The owner verified proxy.py: it only forwards the named model (DEFAULT_MODEL only when none is given), no fallback.
- Phase 9 rules (owner): show the 4 fixed reply wordings for approval BEFORE any real reply is possible (they are config/reply_variants.yaml with approved_by_owner: false; a real reply is refused until the owner sets it true); everything on the mock first; D-027 stays (fail closed if the hidden-content structure is unknown); real replies only in the pilot (phase 13).
- Spec reference: owner message 2026-10-17; D-009, D-017, D-027, D-031
- Deviation from spec: no

### D-035 [2026-10-17] Phase 9 -- reply layer (defaults applied, reversible); fail closed (D-027)
- adapters/darkforums/reply.py is the ONLY module that writes to the forum. send_reply() sends nothing unless ALL hold: leak is `queued`; no successful reply to that thread ever (site_interactions + unique index); hidden-content structure KNOWN (selectors hidden_content_css AND revealed_content_css non-empty: both are EMPTY in config/darkforums_selectors.yaml today, so every REAL-host reply is refused; the mock uses selectors.MOCK_REPLY_STRUCTURE); for a real host also pilot gate open (no PILOT_DONE.flag), auto-reply switch on and not killed, owner-approved wordings; caps; and the thread page really shows the placeholder (otherwise leak -> not_applicable and no reply is sent). A refusal for a structural reason sets leaks.needs_manual_attention + reply_note and writes ONE dashboard alert per reason and day (alerts.script_stopped / normal; never Discord). New columns leaks.needs_manual_attention and leaks.reply_note (+migration).
- Wordings (decision 7): Thanks for sharing. / Appreciate the share, thanks. / Nice post, thank you. / Thanks for the info. They live in config/reply_variants.yaml and in core/reply_variants.APPROVED_WORDINGS (the file must equal the constant, otherwise fail closed). A real reply needs `approved_by_owner: true` AND `approved_sha256` = hash of exactly those words (tools/approve_reply_variants.py --yes, run by the OWNER; editing a word cancels the approval). Currently NOT approved. Random choice, a wording is never reused on a thread.
- Pacing (decision 18, constants in core/config.py): gap 5-15 s via wait_turn('reply') taken inside send_reply; max 20/hour, first-hour ramp max 10 (counted from the very first reply), max 120/day, random 60-180 s pause after every 8-12 replies (queue runner, state in checkpoints); a cap defers (the leak stays queued, the runner stops with "cap: ...", no failure). Queue order = reply_filter.reply_queue (live first, then backfill newest first). Replies run continuously: no owner stop after the first reply; a block (BlockedError) propagates and stops everything.
- Results: after the POST the reply is recorded in site_interactions (success) BEFORE the reveal is checked, so a reply is never repeated even if the reveal is not recognised (then leak `failed` + needs attention). Revealed content goes to raw_leaks.hidden_body_text_raw / hidden_links_raw ({links, images}) / reply_status (the only raw columns allowed to change) and leaks.description/hidden_content_status 'revealed'; hidden links are enqueued as quarantined text rows for the LinkAgent (found_in hidden, never opened); hidden images are listed (URLs only). A failed POST: interaction `failed`, leak `failed`, the batch continues.
- fetch_page: the reply switch (ENABLE_AUTO_REPLY / pilot gate) gates NON-loopback hosts only; KILL_REPLY.flag stops replies everywhere; pace=False lets the reply layer take its own turn. Mock: locked threads (every 5th) with placeholder div.hidden-lock, reply route /newreply.php (checks my_post_key + message, one reveal per session+thread), revealed div.hidden-content; the "after reply" page is MOCK-BUILT: the owner confirms the real one at the pilot.
- tools/run_replies.py (manual --start, mock by default, real host refused by the guard). Real replies only in the pilot (phase 13).
- Spec reference: 05 steps 16-17; phases/09 BRIEF; owner decisions 7, 15-18; D-027, D-030, D-032
- Deviation from spec: no
