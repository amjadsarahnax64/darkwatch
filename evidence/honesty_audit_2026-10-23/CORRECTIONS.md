# CORRECTIONS - statements in my earlier reports that were wrong, were corrected later, or that I am not fully sure about

Order: most important first. "Source" = a file that shows the facts.

## A. Wrong or misleading, discovered by THIS audit (not corrected before)
1. **"Real site NOT contacted" / "real-host counter stays 0".** The RESUME.md status line and my reports used these for the pilot. They were NOT a statement about all history: the real forum **was** contacted **6 times on 2026-10-17** (phase 6 sample capture: 4 pages + 1 login POST + 1 extra thread, owner-authorised, D-022/D-023/D-024; `data/capture_request_count.txt` = 6). Also the "real-host counter" checks I ran (`request_budget.count_real`) could not have seen it: `build_claude/data/` has NO `request_budget.db`, and every request_budget.db on disk lacks the `real_host_requests` table, so `count_real` returns (0, None) for "no counter", which I reported as "0". Source: REAL_SITE_REQUESTS.txt.
2. **"31 calls to 8080 of 40 allowed" and "4 calls to 8082".** 31 is exactly the number of 8080 calls that appear in per-call logs (18 + 7 + 6 from the first pilot-workflow run, which survives only in the session transcript). It is NOT the number of calls made. Not counted anywhere: (a) the agent's own text-classification calls in `tools/image_agent_e2e3.py --part real` (that tool did not redirect the text proxy; roughly one per successful image, >= 27, inferred), (b) the direct text calls of the two replay runs (both showed HTTP 429 on the primary), (c) the 120-second hang when I ran the agent's own test `test_review_2026_10_05.py` against the default (live) proxy URLs by mistake, (d) earlier phases (tools/test_models, compare_models, run_analysis --demo). For 8082 the retained evidence run has 4 calls, but the first (deleted) run had 4 more (8 in total for that task), and the 300-leak task used 6 (a bug: wrong path, HTTP 404) + 20 + 22 = 48 calls while `supervisor/AGENTS_FULL_E2E.md` says "20 of 60". The hard budgets I enforced were enforced only on calls that went through my counting relays. Source: REAL_CALLS.csv / REAL_CALLS_TOTALS.md.
3. **I ran a test against the live proxies without saying so.** The agent test above (webui `/analyze` with a synthetic white image) was run once with the default proxy URLs; it hit the live proxy URLs until the 120 s timeout. I described this test later as "not hermetic" but never said that I had triggered it. No file records how many calls it made.
4. **Timestamps are local time (UTC+03:00)**, not UTC, in every log I wrote (`time.strftime` without gmtime). REAL_CALLS.csv converts them.
5. **`data/image_review.lock` is a tracked, empty file in git** (it appears in `git diff phase-13-done..HEAD --stat`): a runtime lock file I committed by accident with `git add -A`.
6. **Evidence bundle vs. final code.** `evidence/pilot_workflow_2026-10-23/` was produced by the harness BEFORE its last edits (the link/rehearsal stages now close the gate before the link wrapper; relay path hardening). I re-ran the three smoke tests after the edit (they passed) but did not regenerate the bundle, to stay inside the real-call budgets. I said so in one sentence of the report only.

## B. Corrected earlier (listed so nothing is lost)
7. "'mixed' image masked by the vision model: palestine_signal 0 false negative" - RETRACTED: my test image used a font with no Latin glyphs (supervisor/VISION_MODEL_PROBE.md).
8. "Tesseract alone failed on the blurred image" - wrong: the failing image is **rotated** (IMAGE_AGENT_E2E_V3.md addendum).
9. "No real refusal happened, the preamble is unmeasured" - one refusal-style reply (23 characters, MiMo-V2.6-Pro, call n=18) did happen; its text was not stored; two replays did not reproduce it; whether it was a policy refusal or "cannot read" is unknown; preamble effect not attributable (AGENTS_FULL_E2E.md correction section).
10. "0 unfinished links" - meant only "status finished"; 325 of 705 are undecided (`dns_resolution_failed`, retryable) (same file).
11. The first pilot-workflow SIGKILL test was vacuous (the worker had finished before the kill); replaced by a test that proves a mid-run kill (11 success / 9 in_progress / 140 queued, then 160/160 once).
12. Two link expectations I wrote (shortener, redirect-looking = benign) were wrong in the unsafe direction; the agent was stricter (benign on a redacted URL is capped at unknown). They stay in results.csv as `DEVIATION(explained)`.
13. Several of my own harness bugs (relay forwarded the wrong path; model-health cooldown shared between stages; stage flags showing True for rejected images) were fixed before the final runs; their effects on earlier numbers are described in the reports of that time.
14. Earlier I called a single failing `run_acceptance` run "transient"; I never found its cause (the next two runs passed). I do not know what failed.

## C. Where I am less than fully sure (no file settles it)
- The exact number of real calls to 8080 and 8082 over the whole project (see A2).
- Whether the 8082 aggregator really serves the model named in `returned` (the probe saw returned == requested for all 13 models: it may be an echo).
- Whether the 23-character reply was a refusal, an apology, or "unreadable".
- Whether the 429 on the primary text model is permanent or transient (it was 429 in every call on record).
- Whether `lightning` and `gpt-oss` accept real traffic through 8080: never exercised (ultra always answered).
- The "no real-site request since 2026-10-17" statement is supported by the absence of the gate flag and by the code refusing, not by a counter.
- Whether any real Discord message was ever sent in phases 3/12 (tools/send_test_alert.py exists; no log of its use).
- Claims about earlier phases (1-13: tests, audits) rely on PROGRESS.md/AUDIT_LOG.md, which I wrote myself.
