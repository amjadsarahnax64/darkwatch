# RESUME -- where I am

- Current phase: 6
- Status: IN PROGRESS - capture tool built and tested on the mock; WAITING for the owner's "go" before the first real request
- Last completed step: tools/capture_samples.py + tools/sanitize_html.py + tests (121 tests pass); pre-flight given to the owner
- Next exact action: on "go": `bash ../scripts/site_lock.sh acquire claude`, then `.venv/bin/python tools/capture_samples.py --go`; release the lock after; then write parsers against tests/fixtures/real_html/ (never guess selectors); `--purge-raw` when fixtures are verified
- Files in flight: none
- Failing criteria now: unknown (phase 6 not built yet)
- Known issues / blockers: no real request before "go"; any block/403/429 = full stop, Discord alert, no retry; phase 6 must use INSERT OR IGNORE + cursor.rowcount; D-017 allow-list in phase 8
- Last acceptance run: phase 5 PASS
- Owner confirmations so far: phases 1, 2, 3, 4, 5
