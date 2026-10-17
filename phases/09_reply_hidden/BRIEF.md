# Phase 09 -- Reply and hidden content (steps 16-17)

Goal: Reply via limiter, 4 neutral variants, never twice on a thread, reveal stored in raw hidden columns, mock first; the reply switch gates only non-loopback hosts and is turned ON by open_pilot_gate.py (decisions 15-18); mock replies always allowed in tests.
Basis: steps 16-17; F9.

Exit criteria: `bash ../scripts/phase_section.sh 9` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 9`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Reply pacing (Owner decision 18; defaults, all in config, tune in DECISIONS_LOCAL): gap 5-15 s with random jitter (limiter kind 'reply'), max 20 replies/hour, max 120/day, a random pause of 60-180 s after every 8-12 replies, no replies in bursts at start (ramp: first hour max 10). Any block/CAPTCHA => full stop as always. Named constants in core/config.py (N9.2): REPLY_MAX_PER_HOUR=20, REPLY_MAX_PER_DAY=120, REPLY_FIRST_HOUR_MAX=10, REPLY_PAUSE_EVERY=(8,12), REPLY_PAUSE_SECONDS=(60,180). Caps live in the reply layer, not inside wait_turn. The reply switch gates NON-loopback hosts only (mock replies are always allowed in tests); it is ON for the real site only after tools/open_pilot_gate.py opens the gate. Module layout: the reply POST lives in its own module with 'reply' in the name (e.g. adapters/darkforums/reply.py); thread_scraper.py stays GET-only (P6.1). Status mapping: reply_status succeeded <-> hidden_content_status revealed <-> site_interactions success; failed <-> failed; not_attempted <-> queued/pending.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 16 — اختبار آلية الرد على تسريب واحد
نفّذ الرد فعلياً على **تسريب واحد `queued`** عبر `block_detector.py`.
**تحقق:** بعد إعادة التحميل، المحتوى المخفي ظاهر، وسجل بـ `site_interactions`، و`hidden_content_status = revealed`. لا إشارة حظر.

> [v2] [قرار 15] الصيغ الأربع معتمدة؛ لا go-ahead مستقل: الرد آلي ومستمر؛ لا توقف بعد أول رد (قرار 18)، مع ضبط توقيت متحفّظ. [قرار 18: لا توقف بعد أول رد]. على الـmock: اختبر عدم تكرار الرد على نفس الموضوع.

### الخطوة 17 — تشغيل الرد على كل قائمة الانتظار
شغّل نفس الآلية على كل `hidden_content_status = queued`، بالمعدل المحدد بـ `docs/02_TARGET_SITE_darkforums.md`.
**تحقق:** كل القائمة اتحوّلت لـ `revealed` (أو `failed` لحالات فردية معقولة)، بدون أي `system_block` بالمنتصف. إذا توقف بحظر — هاي نهاية الخطوة تلقائياً وتُبلَّغ فوراً، ما تكمل.

> [v2] سقف `rate_limiter` للرد 5-15 ث؛ أي حظر ينهي الخطوة فوراً ويُبلَّغ.

## Criteria

| P8.4 | AUTO | replies pass through wait_turn('reply') and are written to site_interactions | ARCH s3 (reply 5-15 s limiter); DECISIONS (replies recorded) | F1,F9 |
| P8.5 | HOOK | a reply is never sent twice on the same thread; the first is recorded in site_interactions | ARCH/DECISIONS (never repeat on same thread) | F9 |
| P8.M1 | MANUAL | 3-4 neutral text reply variants exist; wording approved by owner | ARCH/DECISIONS (3-4 neutral variants) | F9 |
| P8.M2 | MANUAL | Reply pacing is configurable and conservative (jittered 5-15 s gap, hourly and daily caps, random pauses) and replies run continuously with NO owner stop (decision 18); a block stops everything | owner decision 18 | F9 |
| P8.M3 | MANUAL | Hidden-content reveal works (mock in phase 9; on real posts during the pilot) and is stored in the hidden_* columns without modifying scraped raw_leaks columns | ARCH s3; OPEN_QUESTIONS Q-RAW |  |
| P8.M4 | MANUAL | Owner confirms phase 8 | ARCH s2 |  |
| N9.1 | AUTO | the four approved reply wordings (owner decision 7) all appear in non-test source/config | OWNER_DECISIONS #7 |  |
| N9.M1 | MANUAL | No real reply before the PILOT_GATE conditions are met; afterwards fully automatic, paced per decision 18, no stop after the first reply; the mock proves: random variant, never the same variant twice on a thread, no second reply on the same thread | OWNER_DECISIONS #7 |  |
| N9.2 | AUTO | reply pacing constants exist in code/config: REPLY_MAX_PER_HOUR, REPLY_MAX_PER_DAY (decision 18) | OWNER_DECISIONS #18 |  |

