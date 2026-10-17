# Phase 07 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P7.1 (AUTO) page count is never hardcoded (no literal 535)
- [ ] P7.3 (AUTO) backfill uses the checkpoint table; live uses source_post_id for gap catch-up
- [ ] P7.5 (HOOK) backfill_run: resumable via checkpoint and page count is dynamic (7 and 12 pages), GET only
- [ ] P7.M2 (MANUAL) Owner confirms phase 7
- [ ] N7.M1 (MANUAL) Full real backfill is NOT run before the pilot review; on mock it completes, resumes after kill, and reads the page count dynamically
