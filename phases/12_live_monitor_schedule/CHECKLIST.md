# Phase 12 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P7.2 (AUTO) backfill and live monitor are separate entry points; live interval is 30 minutes in config
- [ ] P7.4 (AUTO) no auto-start (no cron/systemd/@reboot): starting backfill/live is manual
- [ ] P7.6 (HOOK) live_gap_catchup: steady state reads only page 1; after a gap it walks back until a known source_post_id
- [ ] P7.M1 (MANUAL) Backfill and Live run in parallel on the real site without a block, sharing the rate limiter
- [ ] N12.MC (MANUAL) Owner confirms phase 12 (Live Monitor + scheduling; started manually, never auto-start)
