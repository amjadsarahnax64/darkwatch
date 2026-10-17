# Phase 09 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P8.4 (AUTO) replies pass through wait_turn('reply') and are written to site_interactions
- [ ] P8.5 (HOOK) a reply is never sent twice on the same thread; the first is recorded in site_interactions
- [ ] P8.M1 (MANUAL) 3-4 neutral text reply variants exist; wording approved by owner
- [ ] P8.M2 (MANUAL) Reply pacing is configurable and conservative (jittered 5-15 s gap, hourly and daily caps, random pauses) and replies run continuously with NO owner stop (decision 18); a block stops everything
- [ ] P8.M3 (MANUAL) Hidden-content reveal works (mock in phase 9; on real posts during the pilot) and is stored in the hidden_* columns without modifying scraped raw_leaks columns
- [ ] P8.M4 (MANUAL) Owner confirms phase 8
- [ ] N9.1 (AUTO) the four approved reply wordings (owner decision 7) all appear in non-test source/config
- [ ] N9.M1 (MANUAL) No real reply before the PILOT_GATE conditions are met; afterwards fully automatic, paced per decision 18, no stop after the first reply; the mock proves: random variant, never the same variant twice on a thread, no second reply on the same thread
- [ ] N9.2 (AUTO) reply pacing constants exist in code/config: REPLY_MAX_PER_HOUR, REPLY_MAX_PER_DAY (decision 18)
