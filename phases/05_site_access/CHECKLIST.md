# Phase 05 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P5.1 (AUTO) exactly one fetch_page() definition; Playwright imported only in that module (single replaceable layer)
- [ ] P5.2 (AUTO) fetch_page goes through wait_turn (rate limiter) and the block_detector
- [ ] P5.3 (AUTO) login reads credentials from environment; re-login has a hard attempt cap
- [ ] P5.4 (AUTO) startup path references BLOCKED.flag (refuses to run while present)
- [ ] P5.M1 (MANUAL) Login is automatic from .env with a cap of 3; on CAPTCHA/2FA/unexpected page it stops, alerts and falls back to login_manual.py (owner decision 14)
- [ ] P5.M2 (MANUAL) Live-site access happened only while holding scripts/site_lock.sh and with no BLOCKED.flag in any build
- [ ] P5.M3 (MANUAL) Owner confirms phase 5
- [ ] N5.M0 (MANUAL) fetch_page refuses any non-loopback host (hostname/is_loopback, incl. redirects, POSTs, image fetches) unless data/PILOT_GATE_OPEN.flag exists or the sample-capture mode is on (unit test shown)
- [ ] N5.1 (AUTO) real-site guard present in code: is_loopback host check, data/PILOT_GATE_OPEN.flag, SITE_REAL_BASE_URL, PILOT_DONE.flag referenced
