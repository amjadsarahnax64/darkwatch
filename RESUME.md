# RESUME -- where I am

- Current phase: 6
- Status: IN PROGRESS - real samples captured and sanitised (untracked, owner reviewing); parsers not started
- Last completed step: capture done (5 requests, no block); fixtures in tests/fixtures/real_html/ UNTRACKED (excluded in .git/info/exclude) until the owner says commit
- Next exact action: owner reviews fixtures + report; on "commit": remove the exclude line, git add fixtures; then write list_scraper/thread_scraper/dedup against them; --purge-raw when verified
- Files in flight: none
- Failing criteria now: unknown (phase 6 not built yet)
- Known issues / blockers: no real request before "go"; any block/403/429 = full stop, Discord alert, no retry; phase 6 must use INSERT OR IGNORE + cursor.rowcount; D-017 allow-list in phase 8
- Last acceptance run: phase 5 PASS
- Owner confirmations so far: phases 1, 2, 3, 4, 5
