# قائمة تشغيل البايلوت الأول (قراءة وتحليل نص فقط) - بالعربي

> البايلوت الأول: **قراءة + تحليل نص فقط**. الردود مقفلة. الصور مش موصولة بالمونيتور الحي. أقصى حد: **3 تسريبات** و**25 طلب** (`PILOT_MAX_LEAKS` / `PILOT_MAX_REQUESTS`)، صفحة القائمة الأولى فقط.
> هاد **مش أول اتصال** بالموقع: الموقع انلمس 6 مرات يوم 2026-10-17 بالفيز 6 (راجع `docs/PILOT_NOTE.md`).
> كل الأوامر من مجلد المشروع: `cd /home/Tesla/DarkWebProject/build_claude`. الأوامر بدون `source`: بنستعمل `.venv/bin/python` مباشرة.
> إذا أي خطوة فشلت: **وقّف**، ما تكمّل للي بعدها، وشوف عمود "إذا فشل".

## أ) قبل البايلوت (تعملها أنت)

| # | الأمر | المتوقع | إذا فشل |
|---|---|---|---|
| 1 | `git status --short; git log -1 --oneline` | ما في تعديلات (الطباعة فاضية)، وآخر commit هو اللي تعرفه | في ملفات معدّلة: لا تكمّل. اسأل Claude شو هي (G15) أو `git stash` بعد ما تفهمها |
| 2 | `.venv/bin/python -c "from core import agent_runner as a; print(a.vision_policy_installed(), a.local_only_installed())"` | `True True` (باتشات الصور 1-3 مطبّقة) | `False`: طبّق `agent_patches/README_APPLY.txt` (باتش 1 ثم 2 ثم 3). الصور مش جزء من البايلوت الأول، بس المسار لازم يكون سليم |
| 3 | (اختياري، قرار مالك) باتش الروابط الرابع: `cd ../agents && chmod -R u+w link_agent && patch -p1 --dry-run < ../build_claude/agent_patches/link_shortener_policy.patch` ثم بدون `--dry-run`، ثم `cd link_agent && DARKWATCH_MODEL_HEALTH_DB=/tmp/mh_lp.db ../../build_claude/.venv/bin/python tests/test_shortener_policy.py`، ثم `cd /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject --verify && chmod -R a-w agents` | `ALL PASSED (14 checks)` و`ok agents/MANIFEST.sha256` | `FAILED` عند dry-run: لا تطبّق. بدون الباتش القاعدة (shortener/redirect ما بيكون benign أبداً) شغّالة عندنا بطبقة DarkWatch |
| 4 | `curl -s http://127.0.0.1:8080/v1/models` و`curl -s http://127.0.0.1:8082/v1/models` | JSON فيه قائمة نماذج لكل واحد. (8080 بيعدّد الأساسي بس؛ الأساسي ممكن يرجّع 429 عند الاستدعاء: مش عطل) | ما في رد / رفض اتصال: شغّل البروكسي (أنت مالكه، Claude ما بيلمسه). بدون 8080 التحليل بيتأجل ومافي تصنيفات |
| 5 | `env \| grep -E 'DARKWATCH_(DISCORD_MODE\|LINK_WRAPPER\|DISCORD_DRYRUN_FILE\|REQUEUE_SPACING_S)'` | **فاضي** (هالمتغيرات للتجارب فقط؛ `open_pilot_gate.py` بيرفض لو مضبوطة) | `unset DARKWATCH_DISCORD_MODE DARKWATCH_LINK_WRAPPER DARKWATCH_DISCORD_DRYRUN_FILE DARKWATCH_REQUEUE_SPACING_S` |
| 6 | `.venv/bin/python tools/check_env.py` | أسماء `SITE_USERNAME` و`SITE_PASSWORD` و`SITE_REAL_BASE_URL` و`DISCORD_WEBHOOK_URL` بحالة SET (بدون قيم) | `MISSING`: عدّل `.env` بنفسك (Claude ما بيقراه). بدون `DISCORD_WEBHOOK_URL` التنبيهات ما بتوصل |
| 7 | `.venv/bin/python tools/check_system_deps.py` | كل البنود OK (playwright, chromium, tesseract, ...) | ثبّت الناقص حسب الرسالة (`playwright install chromium` مثلاً) |
| 8 | `.venv/bin/python tools/backfill_real_site_ledger.py && wc -l data/real_site_requests.jsonl` | `nothing to do: 6 historical rows ...` ثم `6 data/real_site_requests.jsonl` | الملف ناقص/تالف: الأداة بتعيد بناءه (6 اتصالات تاريخية). **بدون هالسجل البايلوت بيرفض** |
| 8ب | `.venv/bin/python tools/migrate_db.py --db data/darkwatch.db --check` ثم (إذا طلع نواقص) `.venv/bin/python tools/migrate_db.py --db data/darkwatch.db` | `--check` بيعدّد النواقص (قاعدة `data/darkwatch.db` القديمة من 2026-10-18 ناقصها مثلاً: `image_review`, `link_review`, عمود `leak_analysis.needs_reanalysis`)؛ التشغيل الفعلي بيعمل نسخة `data/backups/...premigration...` أولاً وبعدها `--check` بيرجع فاضي | بيفشل: ما تكمّل (الخطوة 9 بتعطي FAIL schema gaps). النسخة المسبقة موجودة للرجوع |
| 9 | `.venv/bin/python tools/preflight_window.py --db data/darkwatch.db --data-dir data` | كل السطور OK/WARN وآخرها `READY` (سطر "real-site request ledger readable: 6 contacts ever") | `NOT READY` + سطر `FAIL`: صلّح السبب (ledger، فلاغ توقف `BLOCKED.flag`/`KILL_*.flag`، قاعدة بيانات قديمة...). فلاغ توقف: افهم السبب أولاً ثم احذفه بإيدك |
| 10 | `.venv/bin/python tools/preflight_reply.py --db data/darkwatch.db` | OK/WARN (WARN "real hidden-content structure UNKNOWN" مقبول: الردود مقفلة بالبايلوت الأول) | `FAIL`: مش مانع للبايلوت النصي لكن `open_pilot_gate` بيطلبه أخضر؛ شوف السطر |
| 11 | `.venv/bin/python tools/backup_db.py --db data/darkwatch.db` | `backup` + `integrity ok` وملف جديد بـ`data/backups/` | فشل النسخ: لا تكمّل (ما في رجعة بدون نسخة) |
| 12 | `bash ../scripts/site_lock.sh status` | `free` | `LOCKED`: حدا ثاني بيستعمل الموقع. استنى أو حرّره (`release NAME`) إذا إنت متأكد إنه ميت. `BLOCKED FLAG:` معناها في حظر سابق: ما تفتح |
| 13 | **تجربة جافة:** `.venv/bin/python tools/open_pilot_gate.py` | سطور `[OK] env`, `tags`, `flags`, `real_url`, `reply_preflight`, `acceptance`, `site_lock` ثم `all checks green (dry run: nothing written; use --open)` | أي `[FAIL]`: البوابة بتبقى مسكّرة (`GATE STAYS CLOSED`). صلّح السطر المذكور |
| 14 | **فتح البوابة (إنت بس):** `.venv/bin/python tools/open_pilot_gate.py --open` | `GATE OPEN: .../PILOT_GATE_OPEN.flag | reply switch: OFF` وبتنفتح لمدة **6 ساعات** بس | ما بتنفتح: شوف الـFAIL. **ما تستعمل `--with-reply`** بالبايلوت الأول |

## ب) أثناء البايلوت

| # | الأمر | المتوقع | إذا فشل |
|---|---|---|---|
| 15 | (نافذة منفصلة، اختياري) `.venv/bin/python tools/run_dashboard.py --db data/darkwatch.db` ثم افتح `http://127.0.0.1:8090` | اللوحة بتفتح؛ الصفحة الرئيسية فيها "waiting for analysis" و"degraded label(s)" | المنفذ مشغول: `--port` رقم ثاني (ممنوع 8080/8081/8082) |
| 16 | **التشغيل:** `.venv/bin/python tools/run_pilot.py` | يطبع أسطر الـledger ثم (بعد دقائق) ملخص عربي: `تسريبات انقرأت: N/3`، `طلبات مستخدمة: M/25`، `تنبيهات`، `الردود: مقفلة`، `البوابة: انسكّرت (PILOT_DONE.flag)`، `أشياء غير عادية: ما في` | `PILOT REFUSED:` + أسباب (بوابة مسكّرة/منتهية بعد 6 س، ledger ناقص، فلاغ، عدّاد مستعمل...): صلّح وأعد. أي قيمة بـ"أشياء غير عادية": اقرأها قبل أي خطوة |
| 17 | مراقبة السجل: `tail -f data/logs/monitor.log` | سطور دورة المونيتور بدون نص تسريب ولا URL | `blocked`/`captcha` بالسجل: **توقف كامل** (الخطوة 20) |
| 18 | إذا بدك توقف يدوياً: `Ctrl-C` على `run_pilot.py`، أو من نافذة ثانية `.venv/bin/python tools/run_monitor.py --stop` | بيسكّر البوابة ويكتب `PILOT_DONE.flag` حتى لو انقطع (SIGTERM/SIGHUP مغطّاة) | ما وقف: `--stop --force` (kill -9) فقط كآخر حل، وبعدها نفّذ الخطوة 21 للتأكد إن البوابة مسكّرة |
| 19 | تنبيه Discord وصلك | تنبيه "palestine leak | leak=N | score=..." (حد أقصى 5/ساعة و20/يوم، بدون نص) | ما وصل: `DISCORD_WEBHOOK_URL` ناقص أو خطأ؛ التنبيهات كلها بتنحفظ بجدول `alerts` وباللوحة |
| 20 | **حظر/كابتشا/403/429 من الموقع** | المونيتور بيوقف لحاله، بيكتب `data/BLOCKED.flag`، وبيرسل تنبيه حرج | **لا تحاول تتخطى ولا تعيد.** اترك الفلاغ، بلّغ Claude، راجع `data/logs/monitor.log`؛ الفلاغ بيحذفه المالك بس بعد فهم السبب |

## ج) بعد البايلوت (تتأكد وتراجع)

| # | الأمر | المتوقع | إذا فشل |
|---|---|---|---|
| 21 | `ls -a data \| grep -E 'PILOT'` | يظهر `PILOT_DONE.flag` ولا يظهر `PILOT_GATE_OPEN.flag` ولا `REPLY_ON.flag` | `PILOT_GATE_OPEN.flag` لسا موجود: `.venv/bin/python tools/open_pilot_gate.py --close` فوراً |
| 22 | `wc -l data/real_site_requests.jsonl` و`.venv/bin/python -c "from core import site_guard as s; print(s.ledger_total(s.config.DATA_DIR))"` | العدد = 6 تاريخية + طلبات البايلوت (طلب+رد لكل اتصال؛ المجموع (total) = 6 + عدد الاتصالات، **≤ 6 + 25**) | أكتر من 31: وقّف وراجع `purpose`/`ts` بالسجل (مشكلة بالسقف) |
| 23 | `.venv/bin/python tools/preflight_window.py --db data/darkwatch.db --data-dir data` | سطر "pilot caps ... (N used)" و`PILOT_DONE.flag exists` (FAIL متوقع هون: البوابة مسكّرة للأبد لحد ما تحذف الفلاغ) | — |
| 24 | `.venv/bin/python -c "from core import model_ledger as m; print(m.totals())"` | استدعاءات 8080 (تحليل النص) بحدود السقف (≤ 40 لكل منفذ لكل جلسة)، و8082 = 0 (ما في صور) | أكبر من السقف: ما بيصير (الكود بيرفض) — إذا صار، بلّغ |
| 25 | `.venv/bin/python tools/requeue_degraded.py --db data/darkwatch.db` (تجربة جافة) | `degraded labels: N {النموذج: العدد}`: كل تصنيف من نموذج غير الأساسي معلّم degraded. لما يرجع الأساسي: `... --apply` (بيسأل الأساسي بس ولا بيخفّض تسمية أبداً) | `llm_unavailable`: الأساسي لسا غايب؛ أعد لاحقاً |
| 26 | راجع اللوحة: التسريبات المخزّنة، التنبيهات، Needs attention (روابط shortener/redirect/darknet للمراجعة اليدوية) | كل شي ظاهر، بدون نص حساس بالتنبيهات | تسريب بتصنيف غريب: راجعه بإيدك، لا تثق بتسمية degraded قبل `requeue_degraded --apply` |
| 27 | `bash ../scripts/site_lock.sh release claude` (أو الاسم اللي اشتغل فيه) | `site lock released` | — |
| 28 | `.venv/bin/python tools/backup_db.py --db data/darkwatch.db` | نسخة جديدة بعد البايلوت | — |
| 29 | أرسل لـClaude: ملخص `run_pilot.py` + `tail -50 data/logs/monitor.log` + عدد الـledger | Claude بيكتب تقرير النتائج | — |

## د) ممنوع / قرارات لاحقة
- **ما تحذف `PILOT_DONE.flag`** ولا تعمل `--reset-pilot` قبل ما تراجع النتائج وتقرر. التكرار = قرار مالك جديد.
- **الردود** (`--with-reply`) مرحلة ثانية مستقلة بجلسة بوابة جديدة بعد قرارك، وبعد ما يخلص M7 (فحص نموذج الرد قبل الحجز) وUnsafeRedirect-كنتيجة (مؤجّلين لقبل الردود).
- **الصور الحقيقية**: مش موصولة بالمونيتور الحي بالبايلوت الأول. تشغيلها (`tools/run_agents.py --agent image ...`) بدها بوابة مفتوحة وقرارك.
- ما تمسّ `.env` عبر Claude، ولا تحط `DISCORD_WEBHOOK_URL` بملفات.
