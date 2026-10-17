# Phase 07 -- Backfill (step 14)

Goal: Full archive read-only, checkpoint resume, dynamic page count, manual start.
Basis: step 14; F6.

Exit criteria: `bash ../scripts/phase_section.sh 7` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 7`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Dynamic page count read from the page every run (the count grows: never hard-code any number, including in test expectations); checkpoint after each page; kill and resume test on the mock.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 14 — Backfill كامل (قراءة فقط) مع checkpoint
وسّع `list_scraper.py` + `thread_scraper.py` (الجزء الظاهر فقط) ليغطي كل الصفحات، مع حفظ `checkpoints["backfill_list_last_page"]` بعد كل صفحة.
**تحقق:** إيقاف السكربت يدوياً بمنتصف التنفيذ ثم إعادة تشغيله يكمل من نفس الصفحة، لا يبدأ من الصفر. بالنهاية، عدد سجلات `leaks` يقارب العدد الكلي (فحص عينة).

> [v2] عدد الصفحات يُقرأ ديناميكياً (اختبر مع 7 و12 صفحة)؛ GET فقط؛ التشغيل يدوي؛ checkpoint بعد كل صفحة؛ فشل صفحة/تسريب لا يوقف الدفعة (try/except لكل عنصر).

## Criteria

| P7.1 | AUTO | page count is never hardcoded (no literal 535) | owner decision (dynamic page count; never hardcode 535) | F6 |
| P7.3 | AUTO | backfill uses the checkpoint table; live uses source_post_id for gap catch-up | ARCH s3 / owner decisions (resumable backfill; gap catch-up) | F6 |
| P7.5 | HOOK | backfill_run: resumable via checkpoint and page count is dynamic (7 and 12 pages), GET only | owner decisions (resumable, dynamic page count, read-only) | F6 |
| P7.M2 | MANUAL | Owner confirms phase 7 | ARCH s2 |  |
| N7.M1 | MANUAL | Full real backfill is NOT run before the pilot review; on mock it completes, resumes after kill, and reads the page count dynamically | OWNER_DECISIONS #13 |  |

