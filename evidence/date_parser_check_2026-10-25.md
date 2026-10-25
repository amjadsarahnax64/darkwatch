# List-row date parser vs the REAL formats (2026-10-25) - local only, no site contact

Source of the strings: the owner's screenshot of the live list (start dates `dd-mm-yy, hh:mm AM/PM`, two-digit year, 12 h clock; relative forms in the same place). Parser: `adapters/darkforums/dates.py::parse_forum_datetime`, used by `list_scraper._parse_row` for the element `.forum-display__thread-date`. Age rule: `core/live_monitor.py::row_age_days / is_recent` (7 days, `WATCH_CATCHUP_MAX_AGE_DAYS`). Tests: `tests/test_forum_dates_real_formats.py` (24, with exactly these strings). "Now" below = 2026-10-25 12:00 on the site's clock.

| text seen | parser returns (site clock) | age (days) vs 2026-10-25 12:00 | 7-day age rule |
|---|---|---|---|
| `23-10-26, 10:45 PM` | 2026-10-23 22:45:00 | 1.55 | FETCH (if the other conditions hold) |
| `07-09-23, 11:26 PM` | 2023-09-07 23:26:00 | 1143.52 | skip (older than 7 days) |
| `22-08-25, 07:02 PM` | 2025-08-22 19:02:00 | 428.71 | skip (older than 7 days) |
| `19-08-25, 03:16 PM` | 2025-08-19 15:16:00 | 431.86 | skip (older than 7 days) |
| `26-08-26, 11:15 AM` | 2026-08-26 11:15:00 | 60.03 | skip (older than 7 days) |
| `17-08-25, 02:43 AM` | 2025-08-17 02:43:00 | 434.39 | skip (older than 7 days) |
| `1 hour ago` | 2026-10-25 11:00:00 | 0.04 | FETCH (if the other conditions hold) |
| `5 minutes ago` | 2026-10-25 11:55:00 | 0.00 | FETCH (if the other conditions hold) |
| `Yesterday` | 2026-10-24 00:00:00 | 1.50 | FETCH (if the other conditions hold) |
| `Today` | 2026-10-25 00:00:00 | 0.50 | FETCH (if the other conditions hold) |
| `Yesterday, 09:30 PM` | 2026-10-24 21:30:00 | 0.60 | FETCH (if the other conditions hold) |
| `Today, 10:04 AM` | 2026-10-25 10:04:00 | 0.08 | FETCH (if the other conditions hold) |
| `weird` | None | - | NOT fetched, counted as `date_unreadable` |
| `(empty)` | None | - | NOT fetched, counted as `date_unreadable` |

Notes
- Two-digit years are read as 20yy and the order as day-month-year (`23-10-26` = 23 October 2026, `07-09-23` = 7 September 2023). The only ambiguity guard is that day and month must be valid (`32-13-26` is unreadable).
- Changes made for this check: the bare words `Today` / `Yesterday` (without a time) did not parse before; they now give midnight of that day. Everything else already parsed.
- The real list markup keeps the absolute date in a `title` attribute (`<span title='05-07-24, 02:34 PM'>Today</span>, 10:04 AM`); the parser reads the visible text (`Today, 10:04 AM` -> today 10:04), tested through the real-like fixture markup.
- UNREADABLE date (empty, free text, impossible date, more than one day in the future): the row is NOT fetched by either stage and is COUNTED as `date_unreadable` (cycle summary key, checkpoint `watch_date_unreadable:<session>` with up to 5 raw texts, and a line in the Arabic session summary "date_unreadable: N [examples]"). Before this change stage 1 counted them as `catchup_undated` only (still present) and stage 2 skipped them silently.
- Time zones: the site's clock offset is unknown; against a window of 7 days an offset of hours is irrelevant. NOT BACKED BY A FILE: that this date is the thread START date and not the last post (assumed from the fixture class name and the owner's description "start dates").

## Which of these rows would be fetched today?
By the AGE rule alone: `23-10-26, 10:45 PM` (Smith Douglas Homes, Clinica Vesalio) YES; every 2023 / 2025 row NO; `26-08-26, 11:15 AM` NO (a 2026 date, but 60 days old); the relative forms and `Today/Yesterday` YES.
**But the age rule is only one of the conditions - this is a finding to decide:**
- Stage 1 (baseline) also requires a thread id ABOVE the highest STORED id. The stored maximum is now `t-107014`. The 2026-10-23 threads were created before `t-107013/107014` (25 Oct), so their ids are lower: stage 1 would NOT fetch them, and the baseline would then mark them SEEN.
- Stage 2 (later cycles) only looks at rows that are not seen. A row on the baseline page is seen. So a 23 Oct thread that is on the first list page at the baseline is marked seen and never fetched by either stage; stage 2 would catch it only if it is NOT on the baseline page and appears on the list later (like `t-106614/106650/106732` did in the first session).
- Therefore, with the policy exactly as approved, Smith Douglas / Clinica Vesalio would be fetched only in that second case. If the goal is to recover recent threads that were never stored, the missing piece is the id condition of stage 1: **proposal (not implemented): stage 1 = every unstored row on the baseline page that started within 7 days (newest first, capped by `--catchup`), without the "id above the stored maximum" condition.** That is one line in `_baseline`; the cost is the same cap (default 5, so the first run could only take the 5 newest of the recent unstored ones), and the 7-day window alone decides. Owner decision.
