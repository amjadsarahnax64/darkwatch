# خطة التقييم - فيز 14 (تحضير فقط، D-070)

> الحالة: **تحضير**. ما في ولا رقم حقيقي لسا. كل الأرقام بهالملف أمثلة عن **كيف تنحسب**، مش نتائج.
> الأداة: `tools/evaluate.py` (قراءة فقط، بتشتغل على **نسخة** من القاعدة، بتكتب بانر `DATA KIND: SYNTHETIC|MOCK|REAL` فوق كل نتيجة، وأي مقياس ناقصه مدخل بتكتب `NOT COMPUTABLE` مع السبب).

## 1. القاعدة الذهبية
1. **اصطناعي ≠ حقيقي.** أرقام الـmock والأدلة الاصطناعية (`evidence/agents_full_e2e_2026-10-23`) بتقيس **التوصيل** (الـpipeline شغّال، السقوف، الأعطال)، مش جودة الكشف على تسريبات حقيقية. ما بتنكتب بتقرير التخرج كأنها دقة.
2. **المالك هو مصدر الـlabels.** ما في label بدون إنسان: الأداة بتطبع قالب (`--labels-template`) والمالك بيعبّيه بإيده.
3. **عيّنة أقل من 30 ما بتنقال كنتيجة.** الأداة بتطبع تحذير `too small to quote` تلقائياً.
4. الأداة ما بتفتح القاعدة الأصلية، ما بتستعمل شبكة ولا `.env` ولا نموذج.

## 2. شو بنقيس وكيف ينحسب

| # | المقياس | التعريف | من وين (DB) | الأداة / SQL |
|---|---|---|---|---|
| M1 | دقة كشف فلسطين Precision | TP / (TP+FP) | آخر صف `leak_analysis` لكل تسريب: `geo_classification='palestine'` مقابل label المالك | `evaluate.py --labels` -> `detection.precision` |
| M2 | استرجاع Recall | TP / (TP+FN) | نفسه | `detection.recall` (والأهم أمنياً: FN = تسريب فلسطيني فات) |
| M3 | حالات `israel_only` / `ambiguous` | عدّ + مراجعة المالك | `latest_analysis_by_geo`, `geo_ambiguous_log` | `counts.latest_analysis_by_geo` |
| M4 | الكمون Latency (تحليل) | `leaks.first_seen_at` -> آخر `leak_analysis.analyzed_at` بالثواني: p50/p90/max | `leaks`, `leak_analysis` | `latency` (تسريب بوقت غير مقروء بينعدّ `skipped`) |
| M5 | العدّ حسب الحالة | تسريبات حسب `origin` و`hidden_content_status`، صور حسب `leak_images.status`، روابط حسب `leak_links.status/final_verdict` | الجداول نفسها | `counts`, `degraded` |
| M6 | نسبة الـdegraded (نص) | صفوف آخر تحليل بـ`needs_reanalysis=1` / كل الصفوف | `leak_analysis.needs_reanalysis` (D-064: أي نتيجة من موديل غير الأساسي) | `degraded.text_degraded` + توزيع `model_used` |
| M7 | نسبة الـdegraded (صور) | `SUM(leak_images.degraded)` / عدد الصور + `image_review` (analysed/unreadable/rejected) | `leak_images`, `image_review` | `degraded.images_degraded` |
| M8 | روابط للمراجعة اليدوية | `leak_links.needs_manual_review=1` + `link_review` (shortener/redirect، D-067) | `leak_links`, `link_review` | `degraded.links_needing_manual_review` |
| M9 | حجم التنبيهات | تنبيهات حسب النوع/الخطورة/اليوم، وحكم المالك (`state`: confirmed / false_positive) | `alerts` | `alerts` ؛ **precision التنبيهات** = confirmed / (confirmed+false_positive) بعد مراجعة المالك |
| M10 | الردود | ناجح/فاشل، وعدد `reply_claims` بدون نتيجة (= "ممكن انرسل" -> مراجعة يدوية) | `site_interactions`, `reply_claims` | `counts.replies_by_status`, `counts.reply_claims_without_a_recorded_result` |
| M11 | التغطية | تسريبات بدون أي تحليل | `leaks` LEFT JOIN `leak_analysis` | `counts.leaks_without_any_analysis` |

### تحقق يدوي بـSQL (نفس الأرقام بدون الأداة)
```sql
-- آخر تحليل لكل تسريب (نفس تعريف الـurgent_leaks)
SELECT a.* FROM leak_analysis a WHERE a.id = (SELECT id FROM leak_analysis WHERE leak_id=a.leak_id ORDER BY analyzed_at DESC, id DESC LIMIT 1);
-- نسبة degraded النص
SELECT SUM(needs_reanalysis), COUNT(*) FROM (<الاستعلام فوق>);
-- تنبيهات حسب يوم
SELECT substr(created_at,1,10), COUNT(*) FROM alerts GROUP BY 1;
```
استعمل دايماً **نسخة** من القاعدة (`cp` للـdb و`-wal` و`-shm`)، مش الملف الشغّال.

## 3. شو البيانات الحقيقية المطلوبة ومن أي خطوة

| المقياس | بيانات مطلوبة | مصدرها | متى بتتوفر |
|---|---|---|---|
| M4, M5, M6, M7, M8, M10, M11 (تشغيلي) | تسريبات حقيقية محللة | **البايلوت** (2-3 تسريبات بعد فتح البوابة، سقف 25 طلب) | بعد تشغيل المالك للـpilot. **عدد صغير جداً**: بتثبت إنو التوصيل شغّال على موقع حقيقي، مش أكثر |
| M1, M2, M3 (دقة/استرجاع) | عيّنة **موسومة بإيد المالك** >= 30 تسريب فيها إيجابيات وسلبيات | **backfill حقيقي** (مؤجّل لحد بعد البايلوت وقرار المالك، قرار 13) أو تسريبات الـlive الي بتتراكم | بعد قرار المالك. مش موجودة الآن |
| M9 (precision التنبيهات) | حكم المالك على كل تنبيه (`confirmed`/`false_positive` من اللوحة) | الـlive بعد البايلوت | تراكمياً |
| قياس جودة قراءة الصور (OCR/vision) على صور حقيقية | صور تسريب حقيقية + نص صحيح من المالك | **غير مسموح الآن**: لا صور حقيقية لمزوّد خارجي إلا الـ2-3 تسريبات بالبايلوت (قرار 5) والـallow-list للـvision فاضية (D-060) | بعد قرار المالك |
| مقارنة الموديلات (الأساسي مقابل الاحتياطي) | تسريبات حللتها سلسلة النص (D-064) ثم أعاد `tools/requeue_degraded.py` تحليلها بالأساسي | بعد ما يرجع الأساسي (حالياً 429) | حسب توفر البروكسي |

## 4. أمر التشغيل (أمثلة)
```bash
# اصطناعي (الدليل الموجود): بيطبع بانر SYNTHETIC وملاحظة "ما بينقال كنتيجة"
.venv/bin/python tools/evaluate.py --source-kind synthetic \
  --db ~/DarkWebProject/evidence/agents_full_e2e_2026-10-23/data/darkwatch.db \
  --results-csv ~/DarkWebProject/evidence/agents_full_e2e_2026-10-23/results.csv \
  --summary-json ~/DarkWebProject/evidence/agents_full_e2e_2026-10-23/summary.json

# بعد البايلوت/الـbackfill: قالب labels يعبّيه المالك، ثم القياس
.venv/bin/python tools/evaluate.py --source-kind real --db data/darkwatch.db --labels-template > labels.csv   # المالك بيعبّي expected_palestine (0/1)
.venv/bin/python tools/evaluate.py --source-kind real --db data/darkwatch.db --labels labels.csv
```
`--source-kind` إجباري؛ الأداة بتحذّر إذا استضافات `raw_leaks` بتناقض اللي صرّحت فيه (مثلاً `real` وكل الروابط loopback).

## 5. حدود معروفة (مكتوبة بصراحة)
- قاعدة الدليل الاصطناعي (`evidence/agents_full_e2e_2026-10-23/data/darkwatch.db`) صورها وروابطها فقط؛ **جدول `leak_analysis` فاضي فيها** (تحليل النص اتسجّل بـ`results.csv`)، ولا فيها عمود `needs_reanalysis` (قاعدة أقدم من D-064) -> `text_degraded` بتطلع `NOT COMPUTABLE` وهذا صحيح مش خطأ.
- رقم الـprecision/recall بـ`summary.json` (`palestine_signal`: tp 62, fp 2, fn 0, tn 82) هو **إشارة فلسطين على صور اصطناعية** والموديل فيها نص مولَّد، مش كشف تسريبات حقيقية.
- الكمون بالـmock مش ممثّل للكمون الحقيقي (بروكسيات، 429، فترات cooldown 30/60/120/180 ث).
- الرد الحقيقي والـbackfill الكامل والـlive ما اتشغّلوا على الموقع الحقيقي: **NOT BACKED BY A FILE** أي رقم عنهم.
