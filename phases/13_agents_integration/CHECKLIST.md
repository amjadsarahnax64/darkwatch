# Phase 13 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P11.1 (AUTO) both agents are run only as `tools/worker.py` subprocesses (agent dirs from DARKWATCH_AGENTS_DIR or config; not copied)
- [ ] P11.2 (AUTO) worker CLI used correctly: --db plus --once/--loop; --requeue-retryable maintenance referenced
- [ ] P11.3 (AUTO) worker result handling: exit codes (0/1/2/3) and the last-line JSON summary are parsed
- [ ] P11.4 (AUTO) scraper side enqueues through insert_discovered_* (loaded by path with unique names) or its own idempotent INSERT; never imports agents
- [ ] P11.5 (AUTO) graceful stop: SIGTERM (not SIGKILL) sent to workers
- [ ] P11.6 (HOOK) offline smoke through the build's own worker launcher: tiny image -> generic/skipped_tiny; onion link -> unknown + manual review; 169.254.169.254 -> quarantine_rejected
- [ ] P11.M1 (MANUAL) Alert rules: worker exit 1/3, write_errors, parked rows and manual-review queue are surfaced to the owner (what counts as an operational alert is NOT defined by the spec)
- [ ] P11.M2 (MANUAL) Consumer rules honoured: generic+degraded/retryable is not final; flagged_numbers unverified; unknown is NOT safe; benign needs complete Tier2 + 2 providers + unredacted URL; needs_manual_review goes to a human queue
- [ ] P11.M3 (MANUAL) End-to-end run on a few real leaks under owner supervision (Tier2 against real APIs has never been tested)
- [ ] P11.M4 (MANUAL) Integration phase confirmed (whole-project sign-off moves to phase 14)
- [ ] N13.M1 (MANUAL) PILOT per PILOT_GATE.md (automatically as soon as the PILOT_GATE.md conditions are met; no signature): 2-3 real leaks, stored, analysed, replied to if queued (replies run continuously, paced), shown on dashboard, then a COMPLETE STOP and report to the owner
- [ ] N13.1 (AUTO) pilot runner caps itself: PILOT_MAX_LEAKS (<= 3) exists and PILOT_DONE.flag is written after the pilot
