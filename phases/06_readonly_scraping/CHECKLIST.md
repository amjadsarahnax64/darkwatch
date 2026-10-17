# Phase 06 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P6.1 (AUTO) scraper/backfill/monitor modules are read-only: no POST/PUT/PATCH/DELETE, no form filling
- [ ] P6.2 (AUTO) scraped posts are stored into raw_leaks with source_post_id (INSERT only)
- [ ] P6.3 (AUTO) per-item failure handling: scraper code has try/except around per-post processing (batch never stops)
- [ ] P6.4 (AUTO) offline parser tests exist with saved HTML fixtures
- [ ] P6.M1 (MANUAL) Read-only live smoke: one real page parsed correctly (post id, title, body, images/links found)
- [ ] P6.M2 (MANUAL) Owner confirms phase 6
