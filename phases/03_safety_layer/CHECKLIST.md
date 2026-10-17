# Phase 03 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P3.1 (AUTO) modules rate_limiter and block_detector exist; hooks file present
- [ ] P3.2 (AUTO) rate limiter uses BEGIN EXCLUSIVE and the table site_rate_limiter in source
- [ ] P3.3 (HOOK) rate limiter state is a SEPARATE file data/rate_limiter.db, table site_rate_limiter(id CHECK id=1, last_request_at REAL), one row
- [ ] P3.4 (HOOK) wait_turn('read') spaces requests 2-5 s apart, also with two concurrent processes
- [ ] P3.5 (HOOK) wait_turn('reply') spaces requests 5-15 s apart
- [ ] P3.6 (HOOK) block_detector does NOT trip on ordinary UI (normal pages, 404, cookie banner, age gate, logged-out login redirect)
- [ ] P3.7 (HOOK) block_detector trips on repeated 403/429, recaptcha/hcaptcha/turnstile, 'verify you are human', explicit block text, odd login redirect while logged in
- [ ] P3.8 (HOOK) on block: BLOCKED.flag created, Discord alert sent, console banner printed; on benign input none of these
- [ ] P3.9 (HOOK) startup refuses while data/BLOCKED.flag exists and starts normally without it
- [ ] P3.10 (AUTO) Discord webhook comes from environment/.env (no literal URL) and a discord module exists
- [ ] P3.M1 (MANUAL) Owner confirms Discord alert reaches the real channel (message format deferred by owner)
- [ ] P3.M2 (MANUAL) Owner confirms phase 3
