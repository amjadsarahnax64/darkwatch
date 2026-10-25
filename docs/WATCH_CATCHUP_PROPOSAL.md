# Catch-up at the start of a watch run - Tier 1 + Tier 2 IMPLEMENTED (D-103, owner approved 2026-10-25); the stored-id floor (c) and the after-downtime variant are NOT implemented
(Sections below are the original proposal; the checklist section هـ-2 in docs/SESSION_CHECKLIST.md describes what runs. D-105 (owner, 2026-10-26): stage 1 has NO thread-id condition (any not-stored row within 7 days, newest first); cap overflow stays UNSEEN for stage 2; --watch reads exactly --pages list pages every cycle. Differences: the cap is `--catchup` (default 5, ceiling 10), stage 2 is 3 per cycle, a retried catch-up thread counts as a normal leak.)

Facts first (all from `evidence/first_watch_session_2026-10-25.md`, local files only):
- At the baseline (02:49 UTC) 20 ids were marked seen and nothing was stored. Three of them (`t-107004`, `t-107005`, `t-107009`) were newer than the highest stored id (`t-106914`): three real new threads that were never fetched. That is the price of the baseline design (D-092).
- 21 ids were skipped by the tid guard. **All 21 are below 106914** (the highest is `t-106732`), i.e. below the highest STORED id, not only below the highest SEEN id. So they are threads that were created before our last stored thread but that we never stored (they were not on the first list page when we stored the others), and that came back onto the first list page later. The guard cannot tell "old thread bumped by a reply" from "thread we never saw". Candidates for your two 2026-10-23 threads: `t-106614`, `t-106650`, `t-106732`, `t-105862`.
- The list row already carries the thread's start date (`ThreadRow.started_at`, `adapters/darkforums/list_scraper.py`), so the creation date is available WITHOUT an extra read (it can be empty for some rows: stored leak 11 has `published_at = NULL`).

## (b) Proposed catch-up policy
**Tier 1 - baseline catch-up (first watch cycle, and the first cycle after a downtime longer than one interval):** from the page-1 rows, candidates = rows that are not in `raw_leaks`, with `tid > highest STORED tid`, and `started_at` within 7 days (config `WATCH_CATCHUP_MAX_AGE_DAYS`). Newest first, at most 10 (`WATCH_CATCHUP_MAX`). Fetch them through the normal path (same guards, same ledger, `origin = live`); mark every other row seen as today. A row with an unreadable date is NOT fetched (fail toward the existing behaviour) and is counted in the summary.
**Tier 2 - guard refinement (every later cycle):** a row that is not seen, not stored, with `tid <= floor` but `started_at` within 7 days is an "unseen recent thread", not a bump: fetch it (cap 3 per cycle, same age limit). A row with an old or unreadable date keeps today's behaviour (skipped and counted). This is what would have caught the 2026-10-23 threads.
Both tiers keep the retry rule (3 attempts, later cycles).

**Extra reads and time (arithmetic on this session's numbers, not measured):**
- Tier 1 in the 2026-10-25 session: +3 reads (`107004/5/9`); worst case +10. Baseline cycle 2 reads go from 2 to 5 (worst 12). The session expectation of "6-8 reads with no new thread" becomes about 9-11 (worst about 18), still far under `--reads 40`.
- Each fetch is paced by the limiter (2-5 s) so +10 reads is about +35 s; analysis of a stored leak took about 26 s per leak in cycle 3 (52 s for 2 leaks), so 10 catch-up leaks are about 5 minutes of the first cycle. The cycle spacing is not changed (the next cycle is scheduled after this one ends).
- Tier 2: at most +3 reads per cycle, in practice 0-3.
- Model calls: the model ledger cap is 40 per port per session; one analysis can use 2-3 calls when the primary answers 429 (cycle 3 used 3 calls for 2 leaks). 10 catch-up leaks could use 20-30 of the 40: raise the cap deliberately or keep the catch-up cap at 5 for the first run.
- Hourly budget (120) and daily (1500): no problem at these numbers.

**Interaction with the leak cap (`--leaks`):** today the cap counts every stored live leak and ends the session when reached. If catch-up leaks counted, `--leaks 5` with 10 candidates would end the session in cycle 2 before the watching starts. Proposal: catch-up leaks are counted in a separate counter with its own cap (`--catchup N`, default 5 for the first run, ceiling 10) and do NOT use up `--leaks`; the total `leaks + catchup` stays under the existing ceiling (50), and the plan printed before the run shows both numbers. Tier 2 fetches count as normal new leaks (they are threads that appeared during the session).
**Interaction with the tid guard:** unchanged for threads older than the age limit. After the catch-up the floor is recomputed from the highest STORED id (see (c)).
**Interaction with retries:** a catch-up fetch that fails goes into the same `watch_retry` set (3 attempts, later cycles).
**Downtime:** the same rule when the monitor restarts after a gap (no catch-up burst beyond the cap; the existing "one cycle after a random 0-300 s delay" stays).

## (c) Floor from the highest STORED tid instead of the highest SEEN tid
Today: `floor = max(watch_max_tid checkpoint, highest stored tid, highest seen tid)`.
- What changes if the floor is the highest stored tid only: threads with `stored_max < tid <= seen_max` that are not in the seen list become fetchable. In this session that set was empty (all 21 skipped ids are below 106914), so **the change alone would have recovered none of the 21 skipped threads**; only Tier 2 (age rule) would. It would have helped only for a thread created between the last stored thread and the baseline and not on the baseline page.
- Benefits: the floor can no longer be raised by threads we never stored (the audit's M2 concern: one huge seen id blinding the session); with Tier 1 the stored maximum moves up as the catch-up stores threads, so the floor tracks reality.
- Risks: more candidates per cycle (bounded by the caps above); with an EMPTY or very old database the stored maximum is low and everything on the page looks new, which is exactly why the age limit and the cap are needed together with it.
- Recommendation: floor = highest STORED tid, the seen list only prevents re-fetching, and the age rule (Tier 2) decides for rows below the floor. This keeps the "bumped old thread" protection (old `started_at`) and removes the blind spot for recent unseen threads.

## What to decide
1. Tier 1 + Tier 2 as written, or only Tier 2? 2. Age limit 7 days? 3. Catch-up cap 10 (first run 5)? 4. Separate `--catchup` counter, or count toward `--leaks`? 5. Unreadable date: skip (proposed) or fetch?
Tests would use the mock forum with synthetic list pages (threads with and without dates, below/above the floor, a failing fetch), plus the cap/ledger assertions used for the retry tests.
