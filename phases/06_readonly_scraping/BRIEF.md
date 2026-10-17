# Phase 06 -- Read-only scraping (steps 11-13)

Goal: list_scraper (one page), thread_scraper (visible fields, images, quarantined links), dedup; raw_leaks INSERT only; parser tests on saved HTML.
Basis: steps 11-13.

Exit criteria: `bash ../scripts/phase_section.sh 6` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 6`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Sample HTML saved to git: strip csrf/my_post_key/username/cookies AND replace post bodies/titles with placeholders (keep the DOM). tools/capture_samples.py is the only code allowed to touch the real site in this phase (allow-listed mode, see CLAUDE.md). Images: the scraper records image URLs in a JSON column on leaks (images_json) and does NOT create leak_images rows yet (the agents need a LOCAL file and G10 forbids UPDATE of leak_images); links are recorded as quarantined leak_links rows as the plan says and never opened. Images are downloaded and inserted as new leak_images rows in phase 13 (core/image_fetch.py).

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 11 — زحف صفحة واحدة من القائمة
اكتب `list_scraper.py` ليقرأ **صفحة واحدة فقط**، عبر `block_detector.py`.
**تحقق:** عدد الروابط المستخرجة يطابق العدد الظاهر بالعين بنفس الصفحة.

> [v2] يُختبر على صفحة محفوظة/mock. ممنوع كتابة selectors من تخمين: افحص HTML فعلي أو عينة حقيقية محفوظة (AGENTS §4).

### الخطوة 12 — استخراج حقول تسريب واحد (ظاهر فقط)
اكتب `thread_scraper.py` (جزء الاستخراج الظاهر فقط)، يضبط `hidden_content_status` إلى `pending` أو `not_applicable` حسب وجود المحتوى المخفي. بنفس الخطوة: استخرج أي صور (→ `leak_images`, `found_in=visible`) وأي روابط داخل نص المنشور (→ `leak_links`, `found_in=visible`, `status=quarantined` دائماً — لا فتح، لا جلب).
**تحقق:** الحقول والصور والروابط المستخرجة تطابق ما هو ظاهر فعلياً بمراجعة يدوية. تأكد يدوياً أن ولا رابط واحد من `leak_links` انفتح أو تم جلبه أثناء الاستخراج.

> [v2] يكتب أولاً `raw_leaks` (القيم الأصلية، INSERT فقط) ثم `leaks`. الصور تدخل `leak_images` بـ`found_in=visible`، والروابط `leak_links` بـ`quarantined` ولا تُفتح. لا تنزيل لأي رابط تنزيل.

### الخطوة 13 — كشف التكرار
اكتب `core/dedup.py`.
**تحقق:** تشغيل الزحف مرتين على نفس الصفحة لا يُنشئ سجل مكرر.

## Criteria

| P6.1 | AUTO | scraper/backfill/monitor modules are read-only: no POST/PUT/PATCH/DELETE, no form filling | ARCH s3 (Backfill is read-only archiving); DECISIONS |  |
| P6.2 | AUTO | scraped posts are stored into raw_leaks with source_post_id (INSERT only) | ARCH s3 (raw_leaks); gap catch-up needs source_post_id | F6 |
| P6.3 | AUTO | per-item failure handling: scraper code has try/except around per-post processing (batch never stops) | START_HERE rule 1 |  |
| P6.4 | AUTO | offline parser tests exist with saved HTML fixtures | ARCH s2 (evidence per phase; no live site needed for parser tests) |  |
| P6.M1 | MANUAL | Read-only live smoke: one real page parsed correctly (post id, title, body, images/links found) | ARCH s3 |  |
| P6.M2 | MANUAL | Owner confirms phase 6 | ARCH s2 |  |

## Real HTML samples (Owner decision 12)
YOU fetch them, automatically, the owner saves nothing and you do NOT wait for a 'go' (Owner decisions 12, 14). Once, at the start of this phase, ONLY IF phases 3 and 5 are tagged done and you hold `site_lock.sh acquire claude`:
1. Log in with credentials from .env (never write the password anywhere), through the rate limiter, read-only.
2. Fetch max 4-6 pages: one list page, one thread page (NO reply), the login page.
3. Strip csrf / my_post_key / username / cookies -> save to tests/fixtures/real_html/ (list_page.html, thread_before_reply.html, login_page.html).
4. The "after reply" page is NOT fetched: build it from the mock; the owner confirms it at the pilot.
5. Any 403/429/CAPTCHA/block: stop, write BLOCKED.flag, tell the owner. Do not retry beyond the cap of 3.
Then write parsers against these files (never guess selectors).


















