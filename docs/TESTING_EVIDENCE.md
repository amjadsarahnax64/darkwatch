# فهرس الأدلة (Testing Evidence) - DarkWatch

آخر تحديث: 2026-10-23 (D-071). كل رقم هون إله ملف أو أمر يثبته؛ اللي ما إله ملف مكتوب **NOT BACKED BY A FILE**.
**أعيد التحقق بأمر واحد (بدون شبكة، بدون بروكسي، بدون `.env`، بدون استدعاء موديل):** `bash tools/make_evidence.sh`

## 0. قاعدة القراءة
- **REAL** = كود المشروع الحقيقي، أو موديل/موقع حقيقي. **FAKE** = سيرفر/موديل/DNS كتبته أنا يجاوب من الحقيقة المكتوبة مسبقاً. **SYNTHETIC** = بيانات مخترعة (نطاقات `.invalid/.test`).
- كل "المتوقع" بكل الجداول كتبه نفس الكاتب (أنا): الدليل هو **دليل توصيل وسلوك** وليس تقييماً مستقلاً. المدقق (`auditor`) والمالك هم المراجعة المستقلة.
- الموقع الحقيقي (darkforums.as) انلمس **6 مرات فقط، كلها 2026-10-17 بفيز 6** بإذن المالك (5 قراءات + POST دخول واحد)؛ البوابة ما انفتحت ولا مرة. المصدر: `data/real_site_requests.jsonl` (6 أسطر) و`evidence/honesty_audit_2026-10-23/REAL_SITE_REQUESTS.txt`.

## 1. الفهرس

| # | الدليل | شو بيثبت | شو **ما** بيثبت | حقيقي / وهمي | كيف تعيد التحقق |
|---|---|---|---|---|---|
| E1 | حزمة الاختبارات `tests/` (آخر تشغيل كامل مسجّل بـ`PROGRESS.md`: 903 passed قبل D-069، والرقم النهائي بالقسم 3) | سلوك الكود: الحراس، السقوف، الفشل نحو الحذر، التوقف عند الحظر، الأعلام الموقّعة، الـlogin بعد تضييق الحارس (D-069) | جودة الكشف على تسريبات حقيقية؛ سلوك الموقع الحقيقي | كود REAL + بيانات SYNTHETIC + mock/وهمي لكل موقع وموديل | `nice -n 10 .venv/bin/pytest -q -p no:cacheprovider` (~7 دقائق) |
| E2 | `acceptance`: `--upto 13` و`--phase 13` | الفحص الآلي من المالك (AUTO/HOOK). بوابة البايلوت بتشغّل `--upto 13` | 5 بنود MANUAL للمالك ما انفحصت؛ ما بيقيس الجودة | سكربت المالك (REAL) فوق الريبو | `python3 ../acceptance/run_acceptance.py --build . --upto 13` ثم `--phase 13` |
| E3 | `../supervisor/HARDENING/00..06` (6 عدسات: L6 safety، L2 pentest، L1 logic، L3 mutation، L4 SRE، L5 scale + clone) | ثغرات انكتشفت وانصلحت (D-047..D-053)؛ L3: 296 mutant و115 اختبار جديد | ما بيثبت "ما في ثغرات"؛ هو عدد محدود من العدسات بنفس المؤلف | تحليل REAL للكود؛ هجمات على mock/temp dirs | قراءة التقارير + `git log` لكل D-0xx؛ اختبارات `tests/test_hardening_*.py` |
| E4 | `evidence/agents_full_e2e_2026-10-23` (الحزمة الكاملة 222MB برا الريبو + `_review.zip` 0.6MB) | 300 تسريب/204 صورة/705 رابط: لا ضياع عناصر، السقوف 3/تسريب و9 إجمالي، القتل SIGKILL ثم استئناف، idempotency، 20 ادعاء | **دقة القراءة** (الموديل فيها وهمي بيرجّع الحقيقة المكتوبة: "1.00" = دقة توصيل)؛ `0 benign` الروابط جزئياً لأنو Tier2/DNS ما اشتغلوا (325 retryable) | الإيجنتات REAL داخل namespace بدون شبكة؛ موديل الرؤية والنص FAKE؛ عينة 20 صورة على 8082 REAL (موديل حقيقي، صور SYNTHETIC) | `python3 verify_claims.py <المجلد>` (20 PASS) أو `make_evidence.sh` |
| E5 | `evidence/pilot_workflow_2026-10-23` (صغيرة بالـgit) + الكاملة برا الريبو | مسار الصور/الروابط/البروفة عبر `run_agents.py` و`run_pilot.py` على الـmock؛ سلسلة النص D-064 (18 استدعاء حقيقي على 8080: الأساسي 429 والـultra جاوب)؛ Discord dry-run (لا رسالة انبعتت) | الروابط: Tier2/DNS وهميين فالأحكام بتثبت قواعد الإيجنت مش المزوّدين؛ البروفة: labels من oracle وهمي (دائري) | REAL كود + mock؛ DNS/Tier2/Discord/موديل الصور وهمي؛ عينة 4 صور 8082 + 18 استدعاء نص 8080 حقيقية | `python3 tools/verify_workflow_claims.py evidence/pilot_workflow_2026-10-23` |
| E6 | `evidence/honesty_audit_2026-10-23` (+ `~/DarkWebProject/evidence/honesty_audit_2026-10-23.zip`) | تصحيح التقارير السابقة: `WHAT_WAS_FAKE.md` (لكل نتيجة شو حقيقي وشو وهمي)، `REAL_CALLS.csv` (134 استدعاء 8082 + 31 على 8080 قبل الـledger)، `REAL_SITE_REQUESTS.txt` (6 لمسات)، `CORRECTIONS.md` | ما بيثبت الاستدعاءات اللي ما إلها ملف (سطور AGGREGATE مذكورة ومش مجموعة) | ملفات REAL مقروءة + إعادة تشغيل أوامر | `evidence/honesty_audit_2026-10-23/CLAIMS_VS_FILES.md` فيه الأمر لكل ادعاء |
| E7 | `data/real_site_requests.jsonl` (D-065) | كل طلب لمضيف غير loopback مكتوب قبل ما يطلع (مضيف فقط، بدون URL/نص)؛ الآن 6 أسطر | ما بيثبت اللي صار قبل D-065 إلا لأنو الـ6 انعبّوا من `config/phase6_historical_contacts.json` (تاريخي من `capture_request_count.txt`) | REAL (ملف المشروع) | `wc -l data/real_site_requests.jsonl` + `make_evidence.sh` |
| E8 | `data/model_calls.jsonl` (D-066) | كل استدعاء حقيقي لـ8080/8082 منذ D-066: الآن **9 استدعاءات، كلها 8080، كلها 2026-10-23** (تشغيلين لـ`tools/text_model_probe.py`): الأساسي 429، الـultra 200 بنفس الاسم، lightning 200 (رد فاضي بالتشغيل الثاني)، gpt-oss timeout 90 ث | ما قبل D-066 (الـ134+31 بـE6 من سجلات وجلسة، مش من هالـledger)؛ ما بيثبت جودة الإجابات | REAL | `make_evidence.sh` (سطر INFO) |
| E9 | `../supervisor/IMAGE_AGENT_E2E*.md` (V1..V3)، `LINK_AGENT_E2E.md`، `AGENTS_FULL_E2E.md`، `VISION_MODEL_PROBE.md` | تقارير الإيجنتين: probe على 8082 (13 موديل × 8 صور، 104 استدعاء)، e2e3 حقيقي على 3 موديلات × 12 صورة، e2e3 مبرمج 12/12 مع TRAP صفر اتصالات | معدلات الرفض لكل موديل: **NOT MEASURED** (البروكسي علّق)؛ تأثير الـpreamble على موديل رافض حقيقي: غير مقاس | موديلات 8082 REAL + صور SYNTHETIC؛ السيناريوهات المبرمجة وهمية | قراءة الملفات + `evidence_sql_cheatsheet` |
| E10 | `tests/fixtures/real_html/` (5 صفحات من الموقع الحقيقي، منظَّفة) | بنية HTML الحقيقية تحت الـparsers (قائمة، تسريب، دخول) | ما بيثبت أي شي عن محتوى؛ صفحة "بعد الرد" ما انجلبت أبداً (مبنية من الـmock وبانتظار تأكيد المالك بالبايلوت) | REAL (منظَّفة؛ خارج git عبر `.git/info/exclude`) | `tests/fixtures/real_html/SANITIZATION_REPORT.txt` |
| E11 | اختبارات الدخول بعد تضييق الحارس: `tests/test_login_after_guard.py` (D-069) و`tests/test_read_only_modules.py` (D-068) | البوابة مفتوحة: POST الدخول يمر ويتسجّل بالـledger؛ إعادة الدخول لجلسة منتهية = POST واحد و3 طلبات بسقف الـ25؛ أي POST/PUT/PATCH/DELETE ثاني ممنوع؛ كوكي منتهي ≠ حظر | ما بيثبت سلوك الموقع الحقيقي عند الدخول (مثلاً 2FA/CAPTCHA) | كود REAL على الـmock (مضيفه مقنَّع كمضيف حقيقي بالاختبار) | `.venv/bin/pytest tests/test_login_after_guard.py tests/test_read_only_modules.py -q` |
| E12 | `tools/open_pilot_gate.py` (جاف، بدون `--open`) | آخر تشغيل 2026-10-23: كل الفحوص `[OK]` (tags 1-12، لا أعلام، `acceptance --upto 13` بلا FAIL، reply preflight، قفل الموقع حر)، **ما انكتب ولا ملف** | ما بيفتح البوابة؛ ما بيثبت جاهزية المالك (النسخ الاحتياطي، migrate) | REAL | `.venv/bin/python tools/open_pilot_gate.py` |
| E13 | `tools/evaluate.py` + `docs/EVALUATION_PLAN.md` (D-070) | يحسب المقاييس من نسخة قاعدة ويكتب نوع البيانات؛ على الدليل الاصطناعي بيطلع بانر SYNTHETIC | **ما في ولا مقياس جودة على بيانات حقيقية** (لا labels، لا بايلوت بعد) | أداة REAL على بيانات SYNTHETIC | `tools/evaluate.py --source-kind synthetic --db <db>` |

## 2. اللي **ما** عنده دليل (مكتوب صراحة)
- أي تشغيل على الموقع الحقيقي بعد فيز 6: الدخول الآلي، القراءة الحية، الـbackfill، الرد الحقيقي، فتح البوابة - **NOT BACKED BY A FILE** (ما صار).
- جودة قراءة الصور وتحليل النص على تسريبات حقيقية، وـTier2 مع مزوّدين حقيقيين، وـDNS حقيقي - ما صار.
- الاستقرار الطويل (أيام) للمراقب الحي - ما انقاس؛ فقط اختبارات SRE/chaos على الـmock.
- موديلات النص الاحتياطية: lightning (رد فاضي) وgpt-oss (timeout 90 ث) فشلوا بالتجربة الحقيقية الوحيدة، والأساسي رجّع 429 بكل المرات المسجلة؛ يعني اللي اشتغل فعلياً هو الـultra فقط (E8).

## 3. آخر نتائج الفحص الكامل (2026-10-24: **1204 passed in 534.50s** (مع `DARKWATCH_REQUIRE_CHROMIUM=1`: بدون skip)، `acceptance --upto 13` 80/80، `--phase 13` 22/22 بعد D-094..D-096 (auditor للدفعة B/C/D: 0 CRITICAL، 1 HIGH، 3 MEDIUM، 5 LOW؛ D-095؛ تقارير المدقّقين بـ`evidence/auditor_reports_2026-10-24/`)؛ الأسطر تحت أقدم)

- الاختبارات الكاملة (بعد D-072..D-076): **943 passed in 774.54s** وتشغيل ثاني بنفس أمر G14 (`-x`): **943 passed in 802.21s**. (قبلها: 922 passed in 435.90s. الزمن تضاعف لأنو الجهاز كان محمّل بعمليات خارج المشروع.)
- `acceptance --upto 13` بعد D-072..D-076: **80/80**. `--phase 13`: **21 pass, 1 fail (G14)** مرتين: مرة `1 failed, 597 passed` (الاختبار الفاشل **ما تعرّف** ولا انعاد)، ومرة `tests timed out (900s)` بسبب حمل الجهاز. **أرقام 922 / 22-22 أدناه هي قبل D-072**.
- `acceptance --upto 13`: **AUTO/HOOK 80 pass, 0 fail, 0 warn, 0 skip of 80**، MANUAL pending 37.
- `acceptance --phase 13`: **22 pass, 0 fail, 0 warn, 0 skip of 22**، MANUAL pending 5.
- `open_pilot_gate.py` جاف: كل الفحوص `[OK]`، ما انكتب شي.
- `bash tools/make_evidence.sh`: ALL CHECKS PASS (20 + 20 + 19 ادعاء).
