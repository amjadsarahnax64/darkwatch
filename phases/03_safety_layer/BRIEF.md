# Phase 03 -- Safety layer (step 10)

Goal: rate_limiter (own file), block_detector, BLOCKED.flag, Discord emergency alert, startup refusal.
Basis: 02_TARGET_SITE v2; step 10.

Exit criteria: `bash ../scripts/phase_section.sh 3` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 3`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Create the hooks file entries for limiter/block hooks. Kill switches are yours to name (record in DECISIONS_LOCAL). Login redirect rule: a redirect to the login page counts as a BLOCK only if the session health check just succeeded (logged_in=True in the hook = health check OK); if the session expired, raise a session_expired alert and re-login (cap 3). A real CAPTCHA during re-login stops everything. On block also INSERT alerts(system_block, critical). BLOCKED.flag first line: `source=mock` or `source=real` (decided from the host). Tests must use a temp data dir. Scaled delays in tests: the limiter takes a scale parameter (default 1.0) that tests/hook set from env ACCEPT_DELAY_SCALE when present; production never sets it.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 10 — كاشف الحظر
اكتب `core/block_detector.py` حسب إشارات الحظر بـ `docs/02_TARGET_SITE_darkforums.md`.
**تحقق:** اختبار بردود HTTP وهمية (403، 429 متكرر، إعادة توجيه لصفحة دخول) يثبت أن الدالة تكتشفها صح وتنشئ تنبيه `system_block` + `data/BLOCKED.flag`.

> [v2] الكاشف يستدعي `rate_limiter.wait_turn` بجانب كل طلب؛ العلامات المحسومة: 403/429 متكررة (أكثر من مرتين متتاليتين)، إعادة توجيه غريبة للدخول مع جلسة صالحة، نص حظر صريح، recaptcha/hcaptcha/turnstile أو «verify you are human». واجهة عادية (كوكيز، +18، شروط، popup، 404، تحويل لصفحة الدخول وأنت خارج الجلسة) **لا** تُطلق شيئاً. عند الحظر: وقف كامل + سجل `alerts(system_block, critical)` + `BLOCKED.flag` + بانر كونسول + Discord عاجل. أضف `discord_notify.py` وجدول معدّلات 2-5 / 5-15 ث (مصغّرة بالاختبار).

## Criteria

| P3.1 | AUTO | modules rate_limiter and block_detector exist; hooks file present | ARCH s3 |  |
| P3.2 | AUTO | rate limiter uses BEGIN EXCLUSIVE and the table site_rate_limiter in source | ARCH s3 (rate_limiter.db, EXCLUSIVE lock) | F1 |
| P3.3 | HOOK | rate limiter state is a SEPARATE file data/rate_limiter.db, table site_rate_limiter(id CHECK id=1, last_request_at REAL), one row | ARCH s3, DECISIONS (separate DB, id=1 CHECK) | F1 |
| P3.4 | HOOK | wait_turn('read') spaces requests 2-5 s apart, also with two concurrent processes | ARCH s3 (read 2-5 s) | F1 |
| P3.5 | HOOK | wait_turn('reply') spaces requests 5-15 s apart | ARCH s3 (reply 5-15 s) | F1 |
| P3.6 | HOOK | block_detector does NOT trip on ordinary UI (normal pages, 404, cookie banner, age gate, logged-out login redirect) | ARCH s3 / DECISIONS (ordinary UI must not stop the system) | F2 |
| P3.7 | HOOK | block_detector trips on repeated 403/429, recaptcha/hcaptcha/turnstile, 'verify you are human', explicit block text, odd login redirect while logged in | ARCH s3 (block triggers) | F2 |
| P3.8 | HOOK | on block: BLOCKED.flag created, Discord alert sent, console banner printed; on benign input none of these | ARCH s3 (stop everything, flag, Discord, banner) | F2 |
| P3.9 | HOOK | startup refuses while data/BLOCKED.flag exists and starts normally without it | ARCH s3 / DECISIONS (startup refuses while flag exists) | F2 |
| P3.10 | AUTO | Discord webhook comes from environment/.env (no literal URL) and a discord module exists | ARCH s3 (Discord ops alerts); credentials only from .env | F2 |
| P3.M1 | MANUAL | Owner confirms Discord alert reaches the real channel (message format deferred by owner) | ARCH s7 item 1 |  |
| P3.M2 | MANUAL | Owner confirms phase 3 | ARCH s2 |  |

