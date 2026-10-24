<!-- extracted unchanged from ../supervisor/AUDIT_LOG.md (the auditor's own log entry) -->
## AUDIT 2026-10-24 - build_claude, range phase-13-done..HEAD (D-068..D-087), auditor (read-only, no full suite, no network)
Ran: tests/test_relogin, test_session, test_session_isolation, test_resource_accounting, test_watchdog, test_scrape_runs_live = 84 passed.
CRITICAL 0 | HIGH 1 | MEDIUM 4 | LOW 10
HIGH H1 tools/run_monitor.py:185 vs :222 - check_url_allowed(args.base_url) runs BEFORE site_guard.activate_session(); with only the session gate open it raises RealSiteRefused
  (simulated: "before activate REFUSED / after activate ALLOWED"), so a real supervised session can never start (fail closed, feature dead). No test starts --session against a non-loopback host with an open gate.
MEDIUM M1 core/fetch.py:144-155,168-171 + tests/test_resource_accounting.py:118 - only the first navigation is charged to the document cap (wait_turn); redirect hops, popups and JS/meta-refresh navigations are
  'main' documents that go to the ledger but are never counted/cut (Chromium follows up to ~20 hops, same forum host only).
MEDIUM M2 core/scheduler.py:130-208 / tools/watchdog.py:52-66 - heartbeat is written only inside _wait_until; a cycle with reads+LLM analysis longer than --stale-minutes (10) gives a false 'heartbeat lost' Discord alert.
MEDIUM M3 core/leak_analyzer.py:287-295 - a PARTIAL (hidden-body) post with model reply_interest low is ARCHIVED (skipped_low_interest) and never replied/revealed: doubt about unseen content becomes 'not relevant'.
MEDIUM M4 core/relogin.py:134-157 + block_detector.py:99 - expiry vs block relies on the detector's wording check, which only reads title/h1/h2 or pages under 1500 visible chars; a ban/forced-logout redirect to a long login page is classed as expiry (once per session, one renewal).
LOW: fetch_image_bytes lacks require_session_cap; check_url_allowed allows http:// and any port on the forum host; kind='reply' can pass the session gate (write_ok) though nothing calls it; Playwright storage_state file is created with default
  umask before chmod (fetch.py:88-89); renewal backups (.bak-*) accumulate with cookies; auth.login resets the global login-failure cap before the new session is verified (auth.py:152); BudgetExhausted after charge_total burns a session read (rate_limiter.py:61-63);
  run_cycle labels KillFlagError as halted_block and SessionTimeUp/stop as failed (live_monitor.py:118-124); watchdog dies on a state-file write error (watchdog.py:88); placeholder phrase inside a normal post marks it PARTIAL and nulls its confidence; PARTIAL positive keeps the model's raw confidence number.
Verified OK: signed flags/HMAC/data_dir binding/TTL/DONE handling; ledger written before every request (route, POST hop, image); redirect hops re-checked; sub-resource tripwire per document and per hour; session isolation via activate_session + require_session_cap in fetch_page;
  relogin counted before any request (hourly 1, daily 2, per-session, reads left); first-expiry counter persisted in request_budget.db; cookie values never written to logs/ledger/sidecar; backup 0600; scrape_runs closed in finally, stale marking under the monitor lock; placeholder stripped before models; DB files 0600.

