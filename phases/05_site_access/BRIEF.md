# Phase 05 -- Site access (steps 7-9)

Goal: Single fetch_page, manual first login script, headless session reuse, health check, capped auto re-login (mock only before PILOT_GATE).
Basis: 02_TARGET_SITE v2; steps 7-9.

Exit criteria: `bash ../scripts/phase_section.sh 5` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 5`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Guard: SITE_BASE_URL defaults to the mock; fetch_page refuses any non-loopback host unless data/PILOT_GATE_OPEN.flag exists (written only by tools/open_pilot_gate.py) or the phase-6 sample-capture mode is on; SITE_BASE_URL is always the mock, real URL only in SITE_REAL_BASE_URL (unit-test incl. redirects and POSTs). Login is automatic from .env (cap 3); only on CAPTCHA/2FA/unexpected page: stop, alert, fall back to login_manual.py (Owner decision 14). The owner fills .env before you start; never read/print it. Build tests/mock_forum now (a pytest fixture starting a local server on 127.0.0.1:8765, never 8080/8081/8090): login with session cookie, list pages (N configurable), thread pages, 403/429 and CAPTCHA modes; keep login/list selectors configurable. Guard details: Playwright route handlers do NOT see redirect hops: use route.fetch(max_redirects=0) and re-check each Location, and check POSTs and image fetches the same way; external non-document sub-resources are aborted silently, only navigations raise. SITE_BASE_URL is ignored by config (always the mock); real URL only in SITE_REAL_BASE_URL. Playwright imports: only in the fetch module (+ login_manual/capture_samples/check_system_deps).

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 7 — تسجيل الدخول اليدوي وحفظ الجلسة
اكتب `scripts/login_manual.py` (متصفح مرئي)، يعطي المستخدم فرصة يسجّل دخول بنفسه (مع Remember Me)، ثم يحفظ `storage_state`.
**تحقق:** ملف الجلسة يُنشأ فعلياً، وحجمه أكبر من صفر.

> [v2] يُختبر بالـmock فقط. [قرار 14: الدخول آلي من .env، يدوي فقط عند CAPTCHA/2FA] أول دخول حقيقي بعد تحقق شروط PILOT_GATE.md الآلية (بدون توقيع). بعده يعيد النظام الدخول آلياً (خطوة 9) بحد أقصى للمحاولات.

> [v2 قرار 12] استثناء: المالك يعمل الدخول الأول **قبل** البوابة، لغرض جلب عينات HTML بفيز 6 فقط (انظر build_claude/PILOT_GATE.md).

### الخطوة 8 — التحقق من الجلسة بوضع headless
اكتب سكربت يحمّل `storage_state` بمتصفح headless، ويفتح صفحة تتطلب تسجيل دخول.
**تحقق:** الصفحة تظهر بحالة "مسجَّل دخول" بدون أي تدخل يدوي.

### الخطوة 9 — فحص صلاحية الجلسة (health check)
اكتب دالة بـ `adapters/darkforums/auth.py`.
**تحقق:** تُرجع True على جلسة صالحة، وFalse مع رسالة واضحة على جلسة تالفة عمداً.

> [v2] أضف إعادة دخول آلي: يتحقق أولاً أن الحساب شغال، ثم دخول من `.env` بسقف محاولات؛ CAPTCHA حقيقي = وقف وتنبيه ولا التفاف.

## Criteria

| P5.1 | AUTO | exactly one fetch_page() definition; Playwright imported only in that module (single replaceable layer) | ARCH s7 item 4 (fetch_page isolation layer) |  |
| P5.2 | AUTO | fetch_page goes through wait_turn (rate limiter) and the block_detector | ARCH s3 (every request passes rate_limiter then block_detector) |  |
| P5.3 | AUTO | login reads credentials from environment; re-login has a hard attempt cap | ARCH s3 (auto re-login with a cap to prevent hangs); credentials only from .env | F5 |
| P5.4 | AUTO | startup path references BLOCKED.flag (refuses to run while present) | ARCH s3 / DECISIONS | F2 |
| P5.M1 | MANUAL | Login is automatic from .env with a cap of 3; on CAPTCHA/2FA/unexpected page it stops, alerts and falls back to login_manual.py (owner decision 14) | owner decision (manual first login) |  |
| P5.M2 | MANUAL | Live-site access happened only while holding scripts/site_lock.sh and with no BLOCKED.flag in any build | WORKSPACE CONVENTION (shared site account) |  |
| P5.M3 | MANUAL | Owner confirms phase 5 | ARCH s2 |  |
| N5.M0 | MANUAL | fetch_page refuses any non-loopback host (hostname/is_loopback, incl. redirects, POSTs, image fetches) unless data/PILOT_GATE_OPEN.flag exists or the sample-capture mode is on (unit test shown) | review item 5 |  |
| N5.1 | AUTO | real-site guard present in code: is_loopback host check, data/PILOT_GATE_OPEN.flag, SITE_REAL_BASE_URL, PILOT_DONE.flag referenced | OWNER_DECISIONS #17 + CLAUDE.md code guard |  |

