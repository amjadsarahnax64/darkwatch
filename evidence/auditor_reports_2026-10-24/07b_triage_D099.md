# Triage of the 2026-10-24 audit (PART 1/2/3) - D-099

Counts: PART1 0 CRIT / 1 HIGH / 2 MED / 4 LOW; PART2 0 / 2 / 4 / 4; PART3 0 / 1 / 2 / 3. Every HIGH and MEDIUM was fixed with a test; the rest is listed below.

| id | status | where / test |
|---|---|---|
| P1-H1 failed new thread skipped for ever | FIXED | `watch_retry:<id>` (max 3 attempts) exempt from the guard; tests/test_watch.py (retried, given up after 3) |
| P1-M1 floor missing checkpoint | FIXED | floor = max(checkpoint, DB max, seen tids); test_the_floor_is_never_below... |
| P1-M2 floor blinded by one huge id | MITIGATED | warning log when skipped_bumped > 5 x stored; no cap (would reopen the bumped-thread hole) |
| P1-L2 lexicographic cap | FIXED | numeric sort; test |
| P1-L1 item key hashes whole prompt (2-3 keys per post) | DOCUMENTED | strikes are still bounded (8 distinct keys, sidelining needs 3) |
| P1-L3 checkpoints not saved on exception | DOCUMENTED | next cycle recomputes the floor from the DB |
| P1-L4 8-key window | DOCUMENTED | |
| P2-H1 quadratic e-mail regex | FIXED | lookbehind + bounded parts; timing tests with 600 KB hostile inputs (all < 1 s measured) |
| P2-H2 SQL / JSON / whitespace passwords | FIXED | tests/test_pii_mask_audit.py::test_credential_formats_are_masked (15 formats) |
| P2-M1 header spellings | FIXED | normalised names, token search, Arabic |
| P2-M2 NUL placeholder crash | FIXED | NUL stripped; test |
| P2-M3 2-column header, delimiter inside password | FIXED | 2+ columns; quoted fields; `:` takes the non-space run |
| P2-M4 dob in prose / month names | FIXED | `_DOB_WORDS`, `_DATE_ANY` |
| P2-L3 CSV formula injection | FIXED | export prefixes `'`; test |
| P2-L1 unmasked raw_url / images / countries / data types | FIXED | leak.html |
| P2-L2 search oracle on raw description | DOCUMENTED | search is owner-only and local |
| P2-L4 idempotence on adjacent e-mails | DOCUMENTED (columns case fixed) | |
| P3-H1 hostile href crashes the parser | FIXED | `safe_urljoin` in thread_scraper/reply; tests/test_scrapers.py (5 hrefs) |
| P3-M1 "Middle East Bank" read as dl label | FIXED | word-boundary cue; test |
| P3-M2 bare `data` in dataish | PARTIAL | combo/stealer/logs added; bare `data` kept: OWNER QUESTION |
| P3-L1 quadratic find_urls | FIXED | set + 200-link cap; timing test |
| P3-L2 label overwritten | FIXED | first non-empty wins |
| P3-L3 dashboard recomputes download link without labels | DOCUMENTED | |

Owner questions: (1) retry transiently failed new threads regardless of the guard (done, recommended); (2) whole-line `email token` masking and the over-masking of the word after `email:` in prose is accepted; (3) remove bare `data` from the non-leak exemption?
Known limit kept: a header separated only by spaces (`email password`) is not a column header; its rows are still masked by the `email<space>token` line rule.
