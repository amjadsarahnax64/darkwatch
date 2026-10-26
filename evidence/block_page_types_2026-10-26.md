# Detector verdicts per page type (D-107) - recorded BEFORE any change of the detector, re-checked AFTER

Pages: `tests/mock_forum/page_types.py` (synthetic text; the mock serves them for a thread URL through the control key `thread_page_type`). The table below was produced with the detector exactly as it was at commit `950a37f` (verdict logic untouched); after adding the evidence capture (`_scan_detail`, `explain`, named pattern list) the verdicts were recomputed and are **identical for all 20 pages**, and `tests/test_block_page_types.py` pins them (also the combined chrome pattern text and the four challenge-markup strings, so a loosened pattern fails a test). Real Chromium against the mock was run for six of the types (removed thread, permission denied, maintenance, rate-limit text, Cloudflare markup, restricted-access text): verdict and evidence agree with the table.

| page type (tests/mock_forum/page_types.py) | HTTP | chars | forum page? | verdict BEFORE any change | rule (evidence) |
|---|---|---|---|---|---|
| `normal_thread_talking_about_captchas` | 200 | 316 | yes | not blocked |  |
| `permission_denied_themed` | 200 | 3381 | no | not blocked |  |
| `permission_denied_bare` | 200 | 106 | no | not blocked |  |
| `removed_thread_themed` | 200 | 3341 | no | not blocked |  |
| `removed_thread_bare` | 200 | 69 | no | not blocked |  |
| `awaiting_moderation_themed` | 200 | 3328 | no | not blocked |  |
| `maintenance_bare` | 200 | 163 | no | not blocked |  |
| `maintenance_bare_503` | 503 | 163 | no | not blocked |  |
| `cdn_bad_gateway_502` | 502 | 136 | no | not blocked |  |
| `cdn_error_520_text` | 200 | 41 | no | not blocked |  |
| `rate_limit_text_bare` | 200 | 62 | no | **BLOCKED** (challenge_or_block_page) | `chrome_text:too_many_requests` in visible_text |
| `rate_limit_text_themed_short` | 200 | 108 | no | **BLOCKED** (challenge_or_block_page) | `chrome_text:rate_limit` in visible_text |
| `access_restricted_text_bare` | 200 | 70 | no | **BLOCKED** (challenge_or_block_page) | `chrome_text:access_blocked` in visible_text |
| `account_banned_text_themed` | 200 | 3319 | no | **BLOCKED** (challenge_or_block_page) | `chrome_text:account_suspended` in visible_text |
| `empty_200` | 200 | 0 | no | not blocked |  |
| `html_skeleton_only` | 200 | 39 | no | not blocked |  |
| `challenge_cloudflare_markup` | 200 | 183 | no | **BLOCKED** (challenge_or_block_page) | `markup:/cdn-cgi/challenge-platform` in markup |
| `challenge_ddosguard` | 200 | 149 | no | **BLOCKED** (challenge_or_block_page) | `markup:ddos-guard.net` in markup |
| `challenge_captcha_widget` | 200 | 114 | no | **BLOCKED** (captcha_or_human_check) | `captcha:widget_class` in markup |
| `challenge_verify_human_h1_long` | 200 | 3688 | no | **BLOCKED** (challenge_or_block_page) | `chrome_text:verify_human` in h1 |

## What the table says
- **Pages that block:** a short page whose visible text is rate-limit / restricted / banned wording (bare or themed, as long as the whole visible text is at most 1500 characters or the wording is in `<title>/<h1>/<h2>`), any page without forum markers that carries challenge markup (`cf-chl-`, `/cdn-cgi/challenge-platform`, `ddos-guard.net`), a captcha widget, and "verify you are human" in an `<h1>`.
- **Pages that do NOT block:** a normal thread page that talks about captchas (it has `post_body`), themed or bare "no permission", "thread does not exist / removed by a moderator" (themed or bare), "awaiting moderation", maintenance pages (200 and 503), a bare `502 Bad Gateway` (status 502 is not 403/429), `error code: 520`, an empty 200 page and an html skeleton. (Those pages fail later in the parser as an item error, not as a block.)
- **Hypothesis "the 9th page was a thread removed by moderators between listing and fetch" (owner item 6b).** The page MyBB shows for a removed / missing thread is "The specified thread does not exist." (themed with the board's header, css and js; the default board text, NOT BACKED BY A FILE for this site). Tested with both the themed and a bare variant: **no detector pattern matches either**, so such a page would have produced an item error ("no post found"), not `challenge_or_block_page`. Also a themed page would have loaded css/js (the ledger shows 0 for the 9th page). The hypothesis therefore does not explain the stop unless the site's removal notice contains one of the matched phrases ("access has been restricted/blocked", "you are blocked/banned", "your account has been banned/suspended...", "too many requests", "rate limit"); that is possible for a thread of a banned user or a restricted section, but unknown. It cannot be confirmed or excluded from the files.
- **A legitimate short site message is flagged** only if it contains one of those phrases. If the owner finds that the 9th thread was such a message, propose a NARROWER rule by page structure only, e.g. "short page that has the board's own header / navigation markup AND a known MyBB message container is a site message: stop the current item, not the whole system", never by dropping a phrase; a CDN or WAF page does not carry the board's navigation.
