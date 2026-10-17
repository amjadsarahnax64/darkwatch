# Phase 02 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P2.1 (HOOK) init_db hook builds the tiered schema: raw_leaks, leaks, leak_analysis, leak_images, leak_links, geo_ambiguous_log, site_interactions, a checkpoint table
- [ ] P2.2 (HOOK) key columns exist: raw_leaks.source_post_id, leak_analysis.leak_id + geo_classification, site_interactions has thread/variant/time columns, checkpoint has a page column
- [ ] P2.3 (HOOK) indices: raw_leaks.source_post_id, leak_analysis.geo_classification, leak_analysis.leak_id
- [ ] P2.4 (HOOK) 'urgent' is a VIEW over geo_classification IN (palestine, israel_only), not a table
- [ ] P2.5 (AUTO) raw_leaks scraped columns are never UPDATEd/DELETEd/REPLACEd (only reply_status, hidden_body_text_raw, hidden_links_raw may be updated)
- [ ] P2.6 (HOOK) main schema is compatible with both agents' db_writer (init_db + insert_discovered_* work on it; image insert idempotent)
- [ ] P2.7 (HOOK) main DB uses WAL journal mode (concurrent worker writers)
- [ ] P2.M1 (MANUAL) Owner reviews the 3-tier design (raw / leaks+leak_analysis / views) and site_interactions semantics
- [ ] P2.M2 (MANUAL) Owner confirms phase 2
- [ ] N2.M0 (MANUAL) watchlist_terms row count equals the item count of config/watchlist.yaml (seeded from the approved content file)
