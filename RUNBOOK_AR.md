# دليل التشغيل (RUNBOOK) - DarkWatch

> الشغل كله **يدوي**: ولا شي بيشتغل لحاله، ولا بعد ما تعمل restart للجهاز، ولا cron ولا service. أنت بتشغّل وأنت بتوقّف.
> كل الأوامر من مجلد المشروع `build_claude` (جوّا WSL).

## 0) قبل أي شي: القاعدة القديمة
إذا القاعدة أقدم من النسخة الحالية، أي أداة بتعمل نسخة احتياطية (`data/backups/`) وبتضيف اللي ناقص لحالها. بتقدر تشوف شو ناقص بدون ما يتغير شي:
```
.venv/bin/python tools/migrate_db.py --check
```

## 1) اللوحة (Dashboard)
```
.venv/bin/python tools/run_dashboard.py            # http://127.0.0.1:8090  (بتفتحها من ويندوز كمان: http://localhost:8090)
.venv/bin/python tools/run_dashboard.py --db data/demo/demo.db     # قاعدة الـdemo الاصطناعية
.venv/bin/python tools/make_demo_db.py             # بتبني قاعدة الـdemo (كل شي مخترع)
```
- لوحة للقراءة فقط (الاستثناء الوحيد: حالة التنبيه new / seen / confirmed / false_positive).
- صفحة **Monitor** بتعرض حالة المراقب: شغّال؟ آخر دورة؟ الدورة الجاي؟ آخر خطأ؟ عدد الطلبات المستخدمة. ما فيها أزرار تشغيل أو إيقاف.
- بتوقفها بـ Ctrl-C. ما بتفتح إلا على `127.0.0.1` وما بتلمس بورت 8080 ولا 8081.

## 2) المراقب الحي (Live Monitor)
```
.venv/bin/python tools/run_monitor.py --start                  # بالواجهة، Ctrl-C بيوقفه بشكل نظيف
.venv/bin/python tools/run_monitor.py --start --background     # بالخلفية، السجل: data/logs/monitor.log
.venv/bin/python tools/run_monitor.py --status                 # شغّال؟ آخر/الدورة الجاي، الطلبات المستخدمة
.venv/bin/python tools/run_monitor.py --stop                   # بيوقفه بلطف (بيستنى لحد دقيقة)
.venv/bin/python tools/run_monitor.py --stop --force           # بس لو ما وقف: kill -9
```
- كل دورة: بيقرأ **أحدث صفحة قائمة** بس، وبيجيب **المواضيع الجديدة** بس، وبيكمّلها بالمسار (تحليل أولي ...). ما بيعيد قراءة الأرشيف.
- الدورة كل 30 دقيقة ± 20% عشوائي. سقف 120 طلب بالساعة و1500 باليوم لكل القراءة (Live + Backfill)، محفوظ بملف `data/request_budget.db` فما بينمسح بإعادة التشغيل.
- لو انقطعت الكهربا أو عملت kill -9: ما بتضل أقفال عالقة. أول ما تشغّله ثاني مرة بيكمل من آخر نقطة بدورة **واحدة** بعد تأخير عشوائي (0 - 5 دقايق)، بدون "تعويض" أو دفعات، وبدون ما يعالج نفس التسريب مرتين.
- لو شغّلته مرتين: التانية بترفض (`REFUSED`).
- `--with-backfill`: بيستعمل الباقي من الميزانية لشرائح Backfill (مطفي افتراضياً؛ الـBackfill الحقيقي بعد البايلوت وبتجربة `--backfill-max-pages 20`).
- `--with-replies`: ردود (على الـmock بس؛ الموقع الحقيقي مرفوض بالحارس ما دام ما انفتحت البوابة وبنية المحتوى المخفي مجهولة).

## 3) الـBackfill (أرشفة قراءة فقط)
```
.venv/bin/python tools/run_backfill.py --start --max-pages 20      # تجربة 20 صفحة
tools/run_backfill.sh --max-pages 20                               # نفس الشي بالـwrapper
```
بيكمل من آخر صفحة (`backfill_list_last_page`) لو وقف. الموقع الحقيقي **مرفوض** قبل ما تنفتح البوابة (بعد البايلوت).

## 4) التنبيهات والإيقاف الطارئ
- **BLOCKED.flag** (`data/BLOCKED.flag`): بينكتب لحاله عند أي حظر / 403 / 429 / CAPTCHA. بيوقف كل شي وبيبعت تنبيه Discord. ما في إعادة محاولة آلية.
  1. اقرأ الملف (أول سطر `source=mock|real`، وبعده السبب والوقت).
  2. افتح الموقع بمتصفحك وتأكد إن الحساب سليم.
  3. بس لما تتأكد: `rm data/BLOCKED.flag`، وبعدها شغّل من جديد.
- **أعلام الإيقاف اليدوي**: أي ملف `data/KILL_*.flag` (مثلاً `KILL_LIVE.flag`، `KILL_BACKFILL.flag`، `KILL_REPLY.flag`) بيوقف المراقب فوراً مع تنبيه، وبيمنع التشغيل لحد ما تحذفه.
  ```
  touch data/KILL_LIVE.flag      # إيقاف طارئ
  rm data/KILL_LIVE.flag         # لما تحب ترجّع
  ```
- تنبيهات Discord: الطوارئ التشغيلية فقط (حظر، توقف المراقب). نتائج التسريبات بتظهر باللوحة بس.
- جرّب Discord: `.venv/bin/python tools/send_test_alert.py`.

## 5) أين اللوجات والملفات
| شو | وين |
|---|---|
| قاعدة البيانات | `data/darkwatch.db` (نسخ احتياطية: `data/backups/`) |
| سجل المراقب (بالخلفية) | `data/logs/monitor.log` |
| قفل المراقب / pid | `data/monitor.lock` / `data/monitor.pid` |
| ميزانية الطلبات | `data/request_budget.db` |
| دور الطلبات (limiter) | `data/rate_limiter.db` |
| الجلسة (كوكيز) | المسار بـ`SESSION_STORAGE_PATH` (صلاحية 600) |
| قرارات وتقدم | `DECISIONS_LOCAL.md`، `PROGRESS.md` |

## 6) الـAgents (ImageAgent / LinkAgent)
بتنربط بفيز 13. لحد هلأ ما في أمر تشغيل لهم.

## 7) ممنوع
- ما تشغّل أي شي على بورت 8080 أو 8081 (هدول للبروكسي حقك).
- ما تعمل cron ولا service للمراقب بدون موافقتك الكتابية.
- ما تحط بيانات حقيقية بقاعدة الـdemo.
