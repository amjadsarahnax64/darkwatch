# PILOT_GATE -- automatic gate (Owner decision 17: NO owner signature)
The builder never edits this file (owner-only). It defines when the builder may leave the mock and touch the real site for the PILOT, without waiting for anybody.

Mechanism: the builder writes `tools/open_pilot_gate.py`; it verifies the list below by running commands (tags, acceptance --upto 13, no BLOCKED.flag, site_lock) and only then writes `data/PILOT_GATE_OPEN.flag` and enables the reply switch (OFF before). `fetch_page` checks that flag. Sample capture (phase 6) uses its own allow-listed mode (see CLAUDE.md).

The gate OPENS by itself when the builder has verified ALL of these (evidence in PROGRESS):
- [ ] Phases 1-12 tagged `phase-N-done`; `python3 ../acceptance/run_acceptance.py --build . --upto 13` shows 0 FAIL on AUTO/HOOK items
- [ ] Step 29 end-to-end run on the mock passes: login (mock), list, thread, reply filter, dedup, analysis, agents, alerts, dashboard
- [ ] block_detector tested: 403/429 repeats, odd login redirect, block text, CAPTCHA => full stop + red alert + data/BLOCKED.flag
- [ ] Rate limiter works (real delays 2-5 s read, 5-15 s reply; scaled delays only in tests)
- [ ] ImageAgent and LinkAgent workers run as separate processes on fixtures (phase 13)
- [ ] Automatic login from .env works on the mock; login_manual.py fallback exists
- [ ] No BLOCKED.flag anywhere, and `site_lock.sh acquire claude` succeeded
(Forum password already rotated by the owner; pilot images go through the proxy: owner decision 5.)

Exception before the gate (Owner decisions #12 and #14): at the start of phase 6 the builder fetches the 4-6 read-only HTML samples (list, thread before reply, login page) AUTOMATICALLY, provided phases 3 and 5 are tagged done and site_lock is held. Login is automatic from .env (cap 3); only on CAPTCHA/2FA/unexpected page: stop, alert, fall back to login_manual.py.

Pilot scope once the gate is open (decisions 15, 16, 18): pull 2-3 leaks, store + analyse them, reply (agreed thank-you wordings) to those that are `queued` including israel_only, continuously and without stopping after the first reply. Reply pacing (Owner decision 18; defaults, all in config, tune in DECISIONS_LOCAL): gap 5-15 s with random jitter (limiter kind 'reply'), max 20 replies/hour, max 120/day, a random pause of 60-180 s after every 8-12 replies, no replies in bursts at start (ramp: first hour max 10). Any block/CAPTCHA => full stop as always. Then the phase-13 end: show the owner the result and wait for confirmation of the phase.