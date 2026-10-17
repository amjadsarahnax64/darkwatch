# Phase 02 NOTES
- core/db.py: schema + connect(); agents' tables created via their init_db loaded by path (dw_image_db_writer / dw_link_db_writer).
- 15 tables + urgent_leaks view; WAL; triggers keep raw_leaks immutable.
- watchlist: config/watchlist.yaml (116 items) -> scripts/seed_watchlist.py -> watchlist_terms (116 rows). normalize_text already in core/normalize.py (used for term column).
- Decisions: D-005, D-006.
