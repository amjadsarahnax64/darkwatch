# First real `--watch` session s20261025T022213Z (2026-10-25) - from the files only

Sources read: `data/real_site_requests.jsonl` (session lines + response lines), `data/request_budget.db` (`lifetime_counters`, `request_log`), `data/darkwatch.db` (`scrape_runs`, `checkpoints`, `leaks`, `raw_leaks`, `leak_analysis`, `alerts`), `data/model_calls.jsonl`, code (`core/fetch.py`, `core/site_guard.py`, `core/scheduler.py`, `core/monitor_cycle.py`, `core/live_monitor.py`, `dashboard/app.py`).
**NOT READ: `data/logs/session-s20261025T022213Z.log`.** My permission settings deny access to `data/logs/` (and I did not work around that). Everything below is derived from the other files; anything that would only be in the log is marked NOT BACKED BY A FILE. If you want the log lines checked, paste them or lift the restriction.
All times UTC (ledger / `scrape_runs`); the owner's local time is +2 h (04:49 local = 02:49 UTC).

## 1. Per cycle
| # | start (first ledger line) | scrape_runs | reads (request_log `read`) | ledger lines (doc / css / js = total) | skipped by the tid guard | new leaks |
|---|---|---|---|---|---|---|
| 1 | 02:24:00 | id 2 **failed** 02:24:04-02:24:17 | 2 (02:24:00 session check, 02:24:04 list) | 3 / 7 / 5 = 15 | none (the cycle died on the list page) | 0 |
| 2 | 02:49:31 | id 3 completed 02:49:36-02:49:49, found 20, new 0 (**baseline**) | 2 (02:49:31, 02:49:36) | 3 / 14 / 11 = 28 | 0 (baseline marks, skips nothing) | 0 |
| 3 | 03:16:27 | id 4 completed 03:16:32-03:17:24, found 2, new 2 | 4 (check, list, 2 thread fetches 03:16:36 and :38) | 5 / 28 / 25 = 58 | not recoverable per cycle (see below) | **2**: leak 14 `t-107014`, leak 15 `t-107013` |
| 4 | 03:46:34 | id 5 completed 03:46:38-03:46:42, found 0, new 0 | 2 (03:46:34, 03:46:38) | 3 / 14 / 11 = 28 | 18 (`monitor_last_result` of the last cycle: `skipped_bumped 18, skipped_total 21, tid_floor 107014`) | 0 |
| total | | 4 runs: 1 failed + 3 completed | **10** (= `lifetime_counters session:s20261025T022213Z` 10; `request_log`: 10 `read` + 115 `subresource`) | **14 / 63 / 52 = 129** (115 sub-resource lines, as you read it) | 21 distinct ids in `watch_skipped` | 2 |

- Session start 02:22:13 (id), monitor started 02:23:37, session baseline 13 leaks, ended **03:53:40** `stopped: session time limit reached` (`monitor_stop_reason`). Tripwires in the ledger: **0**. Alerts since 2026-10-25: **0**. `site_interactions` (replies) since 2026-10-25: **0**.
- Cycle spacing: 25 / 27 / 30 minutes (inside the 24-36 min range). Cycle 1 started 23 s after the monitor, inside the 0-300 s first-delay window.
- Skipped ids per cycle: only the cumulative list (`watch_skipped`, 21 ids) and the last cycle's number (18) are stored. Cycle 3's own count and overlap with cycle 4 are NOT BACKED BY A FILE (the per-cycle `cycle ok:` log line has them; the log was not readable).
- Ledger lines per read: 129 / 10 = 12.9 (the 14 documents include 4 redirect hops that are not reads). The checklist estimate of about 15 lines per read was a little high for this session.

## 2. The 14 document lines = 10 reads + 4 redirect hops
Responses are separate `response` lines linked by `id`.
| cycle | document lines (id, time, answer) | meaning |
|---|---|---|
| 1 | `fea44da5a4e3` 02:24:00 **2xx**; `14636cf44ca5` 02:24:04 **3xx**; `dae90e1f4aef` 02:24:05 **no response line** | session check; list page (answered 3xx); the redirect hop of the list page (unanswered, see section 3) |
| 2 | `e9bba1ed4bcf` 02:49:33 2xx; `34735fa9f9c2` 02:49:36 3xx; `be37fece46e2` 02:49:37 2xx | check; list (3xx); hop (2xx) |
| 3 | `1172c7fa934b` 03:16:29 2xx; `590bf7b40122` :32 3xx; `dee9691d5b47` :33 2xx; `d8365270928e` :36 2xx; `4c89285f6139` :40 2xx | check; list (3xx); hop; thread 1; thread 2 |
| 4 | `bc02f5705c75` 03:46:35 2xx; `a40e0f6879da` :38 3xx; `3b0dd5bbfd15` :39 2xx | check; list (3xx); hop |
So: **reads = 2 + 2 + 4 + 2 = 10**; **hops = 4** (one per cycle: the list page `Forum-Databases?page=1` always answers 3xx first); 10 + 4 = 14. The hop is not a read by design (D-073/D-090: bounded by `MAIN_DOCUMENT_MAX_HOPS`, ledgered, not charged to the read counter). The session read counter (10 of 40) and the `request_log` `read` rows (10) agree.
Whole ledger: 390 `request` lines, 383 `response` lines. The 7 requests without a response are the 6 historical phase-6 lines (never had one) and `dae90e1f4aef`.

## 3. Cycle 1 failure: what the code does with an unanswered request
Facts from the files: `scrape_runs` id 2, `status = failed`, `leaks_found/new = NULL`, `error_log = {"note": "SiteRequestError: Error: Page.goto: net::ERR_FAILED at https://darkforums.as/Forum-Databases?page=1"}`, started 02:24:04, finished 02:24:17 (13 s). The hop `dae90e1f4aef` is logged at 02:24:05. 12 s later the navigation failed. `NAV_TIMEOUT_MS` is 30 s (`core/fetch.py:33`), so this was **not the 30 s timeout**; the underlying exception of the hop fetch is not stored anywhere (NOT BACKED BY A FILE: its class/text).
What the code does (`core/fetch.py` route handler, lines about 195-219):
1. `note_real_request` writes the request line **before** `route.fetch` (fail-closed ledger). So the hop **is counted as a contact**: `ledger_total` counts every `request` line (the 390 includes it), and the 12.9 lines/read figure includes it.
2. `route.fetch(...)` raised a `PlaywrightError`. The response line is written only **after** a successful fetch (`note_real_response` on the next line), so nothing is written. The image path does write an `error` response line on failure (`fetch.py:346`); the page/hop path does not. Nothing marks the line as unanswered: it is only visible by comparing request ids with response ids.
3. The handler's `except PlaywrightError: route.abort()` aborts the navigation, `page.goto` raises, and `fetch_page` raises `SiteRequestError` (sanitised text, `fetch.py:425`).
4. Not a block: `scheduler._one_cycle` catches it as a generic exception: `cycle failed:` warning in the log, `monitor_last_error = SiteRequestError`, `monitor_failures` +1 (stop after 3 in a row, `MONITOR_FAILURE_LIMIT`), **no alert row, no Discord, no flag**. The failed cycle did **not** increment `monitor_cycles` (it shows 3, the session had 4 cycles).
5. Recorded in `scrape_runs` (yes, run 2 above, via the live cycle's error handling, D-080). Monitor page: the "recent runs" table (`dashboard/app.py:312`, last 6 runs with `status`) shows it as `failed` while it is within the last 6 runs; `monitor_last_error` was shown only until cycle 2 succeeded (it is set to empty on the next ok cycle, 02:49:49). The error text (`error_log`) is not on the Monitor page, only in the DB; the count of unanswered requests is shown nowhere.
6. The failure was handled as designed: failures counter reset to 0 at the next ok cycle (`monitor_failures = 0`), next cycle 25 minutes later (normal interval, no extra backoff beyond it).
**Proposal only (no real-site behaviour changed):** (a) on `PlaywrightError` in the hop/page fetch write a response line `status_class: "error"` plus the exception CLASS name (never the message), like the image path; (b) `ledger_breakdown`/`real_site_summary` and the session summary report "requests without an answer: N"; (c) show the failed run's `error_log` and the unanswered count on the Monitor page; (d) an alert only when 2 failures happen inside one session, not on one. The owner decides.

## 4. Threads marked seen at the baseline (cycle 2, 02:49:49) - your question 7a
`watch_seen:s20261025T022213Z` (set 02:49:49, never changed afterwards) holds exactly these **20 ids**:
`t-67193, t-95126, t-75583, t-79328, t-66733, t-18150, t-94973, t-107009, t-91190, t-85979, t-107005, t-94017, t-65957, t-89758, t-668, t-107004, t-60626, t-94314, t-100323, t-105677`.
- **Titles: NOT BACKED BY A FILE.** Only ids are kept for threads that were not stored; the list page HTML is not saved. Only these already stored ones can be named: `t-94973` = leak 2 "Double Counter leak". So I cannot say whether "[US] Smith Douglas Homes | 2026" or "[PERU] Clinica Vesalio" are among them by title. **By id:** only three seen ids are recent (`t-107004`, `t-107005`, `t-107009`, all above the highest stored id 106914); none of the 20 is in the 106xxx range where threads of 2026-10-23 would be (leak 3 `t-106363` was 2026-10-20 and leak 9 `t-106914` 2026-10-24 on the site's clock; this is an inference from stored dates, not a measurement of 10-23).
- The 21 ids in `watch_skipped` (skipped by the tid guard, never fetched): `t-18, t-4053, t-24125, t-35551, t-48662, t-62461, t-64840, t-65932, t-71342, t-71376, t-85222, t-87737, t-88030, t-88238, t-100689, t-104558, t-104577, t-105862, t-106614, t-106650, t-106732`. **`t-106614, t-106650, t-106732` (and `t-105862`) are the candidates for the two threads you saw**: they appeared on the list in cycle 3/4, were not in the baseline, were not stored, and their ids are below the floor (107009 at baseline, 107014 at the end). If you open the two threads and the number in the URL is one of those, your thread was **skipped by the guard, not marked seen at the baseline**. If the number is in neither list, the thread never appeared on the first list page during the session.
- So your hypothesis is right in effect (never stored because the floor passed its id) but the mechanism is the guard, not the baseline marking. The baseline marking did cost three real new threads: `t-107004`, `t-107005`, `t-107009` (higher than any stored id, seen at 02:49, never fetched).
- Stored ids at the start of the session: highest `t-106914`. The floor at the baseline became 107009 (the page's own highest id), at the end 107014.
- The first list page is NOT ordered by creation: it holds `t-668` and `t-18150` next to `t-107009` (bumped or pinned threads). So 20 rows cover a short, irregular window.

## 5. Other observations
- Leaks 14 and 15 were analysed by `nvidia/nemotron-3-ultra-550b-a55b` (`needs_reanalysis = 1`: the primary `super` answered 429 once at 03:16:51 and was in cooldown for the second leak). Categories: `doxxing_service`, `service_advertisement`; both `not_applicable`, both archived. `model_calls.jsonl` grew from 61 to 67 lines (3 calls).
- Leak 15 `t-107013` has the same title as leak 12 `t-103812` (author `shadowdev` vs `kero07`): see `docs/DUPLICATE_TITLE_PROPOSAL.md`.
