<!-- extracted unchanged from ../supervisor/AUDIT_LOG.md (the auditor's own log entry) -->
## 2026-10-24 AUDIT D-092 (--watch session, categories) - auditor
Scope: git diff ca56990..HEAD (core/live_monitor.py _baseline/also_known, core/monitor_cycle.py watch branch, tools/run_monitor.py, tools/run_session.py, core/categories.py, tools/normalize_categories.py). tests/test_watch.py + test_categories.py: 26 passed.
CRITICAL 0 / HIGH 0 / MEDIUM 2 / LOW 4.
M1 core/live_monitor.py:_baseline: no minimum-row sanity; a truncated/partial list page (1 row) is persisted as the whole baseline, so next cycle treats the other ~29 existing threads as NEW and stores up to --leaks old threads. Fix: compare against rows already in raw_leaks / min rows / refuse if < N.
M2 known() by id only: if the list sorts by last activity, an OLD thread (not in page-1 baseline, not in DB) bumped by a reply is "new" and consumes the leak cap. Same as normal live; document or filter by started_at >= session start.
L1 monitor_cycle.py watch branch: `json.loads` accepting "[]"/"null"/non-list -> also_known falsy -> everything new (TypeError for ints). Require non-empty list of str.
L2 restart of same session id via run_monitor WITHOUT --session-watch ignores watch_seen (fetches seen threads). Refuse if watch_seen exists and flag off.
L3 max_ids=500 truncation harmless (page ~30 rows). L4 category rules: "card" matches "discard", "service" matches "customer_service_data" (proposal only, unused).
Verified OK: baseline = one guard()+one list_source(1) via counted(), no thread fetch/store, checkpoint written last (no half baseline), failure -> scrape_runs failed and retry; restart keeps baseline; cap counted from DB (origin live minus session_baseline), max_new=left, MonitorDone at cap; also_known only passed from the watch branch, default None elsewhere; guards/deadline unchanged.

