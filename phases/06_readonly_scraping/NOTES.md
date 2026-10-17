# Phase 06 NOTES
- Real samples captured with tools/capture_samples.py (6 requests total, 1 login POST); sanitised copies in tests/fixtures/real_html/ are UNTRACKED until the owner says commit (excluded via .git/info/exclude).
- Parsers: adapters/darkforums/list_scraper.py, thread_scraper.py, dates.py; storage: core/dedup.py, core/agent_db.py.
- Unknown: real hidden-content markup (no sample shows it). Reply form fields are known (see D-025).
