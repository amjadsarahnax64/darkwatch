# PILOT_NOTE - the pilot is NOT the first contact with the real site

The real forum (darkforums.as) was contacted **6 times on 2026-10-17** during phase 6, the owner-authorised sample capture (OWNER_DECISIONS 12 and 14, "GO" D-022 and D-024): 4 pages, 1 login POST and 1 extra thread. No reply, no download, no block. Evidence: `data/capture_request_count.txt` (= 6), `DECISIONS_LOCAL.md` D-023/D-024, `PROGRESS.md`, and the append-only ledger `data/real_site_requests.jsonl` (the 6 contacts are backfilled there and marked `historical`).

So the pilot is the **first contact after phase 6**, not the first ever. From now on every contact with a non-loopback host is written to the ledger (host only, never a URL, body or text) BEFORE the request leaves, and `tools/run_pilot.py` / `tools/preflight_window.py` refuse to run when the ledger is missing or unreadable and print its total.
