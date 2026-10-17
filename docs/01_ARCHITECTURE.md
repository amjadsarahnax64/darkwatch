# البنية العامة للنظام  [v2]

> v2 (2026-10-08): الأصل محفوظ؛ تعديلات معلَّمة `[v2 L#]`. الباني الآن **Claude Code** (مش هيرمز)؛ هيرمز لاحقاً ومستقل. الإيجنتان ImageAgent وLinkAgent **جاهزان ومقفلان** بمجلد `agents/` (قراءة فقط) ويُربطان بآخر فيز بعمليات مستقلة.

## مبدأ التصميم الأساسي
كل موقع مستهدف = وحدة **adapter** مستقلة (دخول + قراءة الصفحات + أي سلوك خاص بالموقع). قاعدة البيانات، التحليل، والتنبيه **مشتركة** بين كل المواقع. موقع جديد لاحقاً = adapter جديد فقط.

## خريطة المجلد الفعلية (داخل `~/projects/darkwatch`)
```
darkwatch/
├── requirements.txt
├── adapters/
│   └── darkforums/
│       ├── auth.py            # دوال إدارة الجلسة (فحص صلاحية، تحميل storage_state)
│       ├── list_scraper.py    # زحف صفحات القائمة (Forum-Databases) + استئناف من checkpoint
│       └── thread_scraper.py  # زحف تسريب فردي + إرسال الرد لكشف المخفي عند الحاجة
├── core/
│   ├── db.py                   # طبقة الوصول لقاعدة البيانات
│   ├── dedup.py                 # كشف التكرار
│   ├── llm_client.py            # عميل موحّد للاتصال بالبروكسي (مع retry/backoff)
│   ├── block_detector.py        # كشف إشارات الحظر على كل طلب، قراءة أو كتابة
│   ├── rate_limiter.py          # [v2 L7164] wait_turn('read'|'reply') على data/rate_limiter.db
│   ├── normalize.py             # [v2 L5040] تطبيع عربي للنص والمصطلحات + تطابق watchlist
│   ├── model_health.py          # [v2 L5861] دائرة قطع للنماذج النصية
│   ├── discord_notify.py        # [v2 L4606] طوارئ تشغيلية فقط، webhook من .env
│   ├── agent_runner.py          # [v2 A7] يشغّل tools/worker.py للإيجنتين كعمليات OS مستقلة
│   ├── config.py                # [v2] ثوابت: عتبات geo 0.70/0.30، فواصل السرعة، مفاتيح الإيقاف
│   ├── vision_analyzer.py       # [v2] غلاف رفيع: يُدخل صفوف leak_images ويستدعي worker الـImageAgent (لا تحليل بالكود هنا)
│   ├── leak_analyzer.py         # تحليل أولي (preliminary) وكامل (full)
│   ├── palestine_pipeline.py    # مسار التحليل الفلسطيني المعمّق
│   └── alerts.py                # إنشاء وعرض التنبيهات (تسريب أو نظام)
├── scripts/
│   ├── login_manual.py          # تسجيل دخول يدوي لمرة واحدة، يحفظ الجلسة
│   ├── seed_watchlist.py        # يقرأ config/watchlist.yaml ويعبّي جدول watchlist_terms
│   └── test_models.sh           # (من مجلد البروكسي) فحص دوري لصلاحية أسماء الموديلات
├── dashboard/                    # لوحة تحكم محلية Flask
├── config/
│   └── watchlist.yaml            # قائمة كلمات ومصطلحات فلسطين (مصدر البيانات لـ watchlist_terms)
├── data/
│   ├── darkwatch.db               # قاعدة بيانات SQLite (WAL)
│   ├── rate_limiter.db            # [v2] ملف منفصل: جدول site_rate_limiter فقط
│   ├── raw_html/                   # نسخ HTML خام محفوظة
│   └── BLOCKED.flag                # يظهر فقط عند رصد حظر — يوقف أي تشغيل تلقائي لاحق
├── tests/                           # pytest لمنطق core/ الحتمي فقط (dedup, db, checkpoints, llm_client retry)
│   ├── fixtures/                    # [v2] صفحات HTML محفوظة + صور اصطناعية
│   └── mock_forum/                  # [v2] سيرفر محلي يحاكي المنتدى (قوائم، مواضيع، reply، 403/429، CAPTCHA)
└── acceptance_hooks.py              # [v2] يربط فاحص القبول بكودك الحقيقي
```

## المكوّنات ووظائفها

| المكوّن | الوظيفة |
|---|---|
| `adapters/darkforums/auth.py` | فحص صلاحية الجلسة، تحميل storage_state |
| `adapters/darkforums/list_scraper.py` | تصفح صفحات `Forum-Databases`، استئناف تلقائي من آخر checkpoint |
| `adapters/darkforums/thread_scraper.py` | استخراج الحقول الظاهرة، وإرسال الرد لكشف المخفي عند `hidden_content_status = queued` |
| `core/dedup.py` | بصمة (hash) لكل تسريب لمنع التكرار |
| `core/block_detector.py` | يُستدعى قبل قبول أي استجابة من الموقع كناجحة؛ عند رصد حظر يوقف كل شيء وينبّه |
| `core/vision_analyzer.py` | وصف نصي لأي صورة مرفقة |
| `core/leak_analyzer.py` | تحليل أولي على النص الظاهر، وتحليل كامل بعد الكشف |
| `core/palestine_pipeline.py` | يُفعَّل تلقائياً عند `palestine_flag = true` |
| `core/alerts.py` | تنبيهات تسريب فلسطيني + تنبيهات نظام (حظر، انتهاء جلسة) |
| `dashboard/` | واجهة محلية، فيها بانر تحذير ثابت عند وجود `BLOCKED.flag` |

## تدفّق البيانات (بعد إعادة الترتيب حسب استراتيجية "تحليل أولاً، رد بعدين")
```
auth.py (تحقق من الجلسة)
   → list_scraper.py (كل صفحات Forum-Databases، قراءة فقط، مع checkpoint)
   → thread_scraper.py (الحقول الظاهرة فقط لكل تسريب)
   → [v2] raw_leaks (INSERT فقط: القيم الأصلية الظاهرة ما تتغيّر أبداً) ثم leaks
   → dedup.py (جديد أم مكرر؟ بـsource_post_id ثم content_hash)
   → leak_analyzer.py [pass_type=preliminary] (تصنيف أولي بناءً على الظاهر + إشارات watchlist)
   → حساب geo_classification تلقائياً (palestine / israel_only / ambiguous) — بدون توقف، بدون تدخل بشري:
        → israel_only: يُحفظ بالوسم وينتهي عنده، بدون تنبيه
        → ambiguous: سجل سلبي بـ geo_ambiguous_log (لا يوقف شيء)، يكمل عادي ↓
        → palestine: يكمل عادي ↓
   → قرار: هل يستاهل كشف المخفي؟ [v2: فلتر طبقتين — تطابق watchlist مؤكَّد (alias بعد التطبيع) = رد آلي؛ وإلا LLM متساهل للغامض]
        → لا: يبقى بحالته الظاهرة، ينتهي المسار هون
        → نعم: hidden_content_status = queued
   → thread_scraper.py (إرسال رد → كشف المخفي → تحديث الوصف + استخراج صور/روابط المخفي)
   → [v2] ImageAgent worker (لأي صور، ظاهرة أو مخفية) + LinkAgent worker (روابط النص، حجر صحي ثم فحص خارجي) — عمليات مستقلة، هما الكاتبان الوحيدان لأعمدة تحليلهما
   → leak_analyzer.py [pass_type=full] (تحليل نهائي بالنص الكامل، يعيد فحص إشارة إسرائيل أيضاً)
   → [إذا geo_classification = palestine] palestine_pipeline.py (سبب، أثر، ربط، تنبيه)
   → dashboard/ (عرض كل شيء: تسريبات، تنبيهات فلسطين، سجل الحالات الغامضة (اختياري السحب) — أقسام منفصلة)

ملاحظة: leak_links (أي رابط داخل نص المنشور) يُخزَّن كنص خام فقط بكل مراحل الاستخراج، ولا يُفتح تلقائياً بأي نقطة من هذا التدفّق.
```
كل طلب بهذا التدفّق (قراءة أو رد) يمرّ أولاً عبر `core/block_detector.py`.

## وضعا التشغيل
- **Backfill**: تشغيل لمرة واحدة، قراءة فقط، على كل صفحات الأرشيف، قابل للاستئناف عبر `checkpoints`.
- **Live Monitor**: تشغيل دوري بعد انتهاء الـ backfill، يفحص الصفحة الأولى فقط، ويمرّر أي تسريب جديد مباشرة على نفس مسار "تحليل أولاً، رد بعدين" فوراً.

## [v2] قواعد معمارية مضافة
* **عملية OS لكل إيجنت:** `agents/image_agent` و`agents/link_agent` كلاهما فيه `core/` و`agent.py` بنفس الاسم ⇒ ممنوع استيرادهما بعملية بايثون واحدة. التشغيل عبر `python3 tools/worker.py --db DB --once|--loop` كعملية فرعية؛ التوازي عمليات مش threads؛ إيقاف نظيف بـSIGTERM. العقد: `spec/CONTRACTS.md`.
* **الإيجنت ما يكتب DB أبداً**؛ الـworker هو الكاتب الوحيد لأعمدة التحليل.
* **فشل العنصر الواحد لا يوقف الدفعة** — كل خطوة ترجع `{status, reason}`.
* **Mock-first / PILOT_GATE:** بناء واختبار كل شيء على `tests/mock_forum` وfixtures. أي طلب للموقع الحقيقي مرفوض قبل تحقق شروط `PILOT_GATE.md` الآلية [v2 قرار 17]. بعدها: بايلوت 2-3 تسريبات (مع الرد، قرارات 15-18)، ثم توقف كامل ومراجعة المالك.
* **منظومة التحقق:** فاحص القبول `acceptance/run_acceptance.py` هو الحكم، ومدقّق مستقل (subagent) لكل فيز، وبعدها تأكيد المالك. ما نصدّق تقرير الطرف عن نفسه.
* **الداشبورد** للقراءة فقط على DB، منفذ قابل للضبط من البيئة (ليس 8080/8081)، والوصول عن بعد مؤجَّل لما يكتمل ~90% [v2 L8254]. أنت (المالك) بتبني لاحقاً إيجنت المشرف خارج هالمشروع — لا تبنيه [v2 A8].
