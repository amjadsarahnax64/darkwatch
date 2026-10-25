# Proposal: flag reposted leaks (same ad, new thread) - PROPOSAL ONLY, nothing implemented

## What happened (from `data/darkwatch.db`, read-only)
- Leak 15 (`t-107013`, actor `shadowdev`, stored 2026-10-25 03:16:43) has exactly the same title as leak 12 (`t-103812`, author `kero07`, 2026-10-16): "BAN ANY ACCOUNT FACEBOOK / TIKTOK / INSTAGRAM".
- The bodies are 97.3% similar (`difflib` ratio on 832 vs 788 characters), but `content_hash` differs, so the existing exact-hash check (`core/dedup.py:25,125`, title+body normalised, sha256) did not match.
- **The actor (author column `actor`) is different** (kero07 vs shadowdev), so a rule "normalised title + author" would NOT have caught this case. It is a reposted/copied ad by another account (leak 14 is also by `shadowdev`, different title).
- Both leaks were archived as non-leak (`service_advertisement`, `doxxing_service`), so no harm happened; the point is noise and a possible case where a REAL leak is reposted.

## Proposed rule (soft flag, never an automatic drop)
Compute at store time `title_key = casefold(NFKC(title))` with emoji, punctuation, bracket prefixes like `[US]` and whitespace removed (keep letters/digits of any script). A new leak is a **possible repost** of the OLDEST earlier leak with the same `title_key` when `len(title_key) >= 12` (short titles like "database" are too generic).
Strength, shown on the page:
- **same title + same author** = "repost by the same author" (strong);
- **same title + different author** = "same title as #N by another author" (medium; the leak 12 / 15 case);
- **different title but body similarity >= 0.9** (difflib or shingle hash on the first 2000 chars) = "very similar text to #N" (medium).
Never merge or delete: each thread is a separate source event (a new thread may carry new links or proof).

## What the dashboard should show
- Leak page: a badge near the title "possible repost of #12 (same title, other author)" with a link, plus the first leak's category and geo, so the owner sees at once that it was already judged.
- Leaks list: a small `repost of #12` marker in the title column and a filter "hide reposts".
- Needs attention / Urgent / alerts: unchanged (a repost of a Palestinian leak must still alert); the alert text may add "(repost of #N)".
- Reply queue: a repost of a leak already replied to or archived is not queued again without the owner (it would be a second reply to the same content from a different thread: allowed by the reply rules, but the owner should see it).
- Storage: one nullable column `leaks.possible_repost_of` (+ `repost_kind`); a read-only backfill tool in dry-run mode first (like `reevaluate_queue`). No schema change was made.

## Cost and risk
No extra site reads (uses stored data). False positives: generic titles (mitigated by the length floor) and different victims with a template title ("Database 2026"); this is why it is a flag, not a filter. Tests would use synthetic titles only.
