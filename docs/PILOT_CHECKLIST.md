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
| 3 | **باتش LinkAgent الرابع** (`agent_patches/link_shortener_policy.patch`، قاعدة "shortener/redirect ما بيكون benign أبداً"). **التوصية: طبّقه قبل البايلوت** لكنه **مش شرط** للبايلوت الأول: البايلوت (`run_pilot.py`) بيخزّن الروابط كنص ولا بيشغّل LinkAgent؛ وطبقة DarkWatch (`link_review`) بتفرض القاعدة أصلاً بدونه. الباتش بيخلّي عمود الإيجنت نفسه يتوافق. الإجراء (نفس إجراء باتشات الصور): ① `cd /home/Tesla/DarkWebProject/agents && chmod -R u+w link_agent` ② تجربة جافة `patch -p1 --dry-run < ../build_claude/agent_patches/link_shortener_policy.patch` (المتوقع: `checking file link_agent/agent.py` و`checking file link_agent/tests/test_shortener_policy.py` بدون FAILED) ③ `patch -p1 < ../build_claude/agent_patches/link_shortener_policy.patch` ④ اختباره: `cd link_agent && DARKWATCH_MODEL_HEALTH_DB=/tmp/mh_lp.db ../../build_claude/.venv/bin/python tests/test_shortener_policy.py` (المتوقع: `ALL PASSED`، 14 فحص) وبعده اختبار الإيجنت القديم `DARKWATCH_MODEL_HEALTH_DB=/tmp/mh_lp.db ../../build_claude/.venv/bin/python tests/test_agent_dry_run.py` (المتوقع: `ALL PASSED`) ⑤ المانيفست: `cd /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject && python3 scripts/make_manifests.py /home/Tesla/DarkWebProject --verify && chmod -R a-w agents` (المتوقع: `ok agents/MANIFEST.sha256 (N files)`) | الـdry-run فشل (FAILED/rejects): **لا تطبّق**؛ ارجع `chmod -R a-w agents` وبلّغ. الاختبار فشل بعد التطبيق: اعكس الباتش `patch -R -p1 < ...` ثم المانيفست من جديد |
| 4 | `curl -s http://127.0.0.1:8080/v1/models` و`curl -s http://127.0.0.1:8082/v1/models` | JSON فيه قائمة نماذج لكل واحد. (8080 بيعدّد الأساسي بس؛ الأساسي ممكن يرجّع 429 عند الاستدعاء: مش عطل) | ما في رد / رفض اتصال: شغّل البروكسي (أنت مالكه، Claude ما بيلمسه). بدون 8080 التحليل بيتأجل ومافي تصنيفات |
| 5 | `env \| grep -E 'DARKWATCH_(DISCORD_MODE\|LINK_WRAPPER\|DISCORD_DRYRUN_FILE\|REQUEUE_SPACING_S)'` | **فاضي** (هالمتغيرات للتجارب فقط؛ `open_pilot_gate.py` بيرفض لو مضبوطة) | `unset DARKWATCH_DISCORD_MODE DARKWATCH_LINK_WRAPPER DARKWATCH_DISCORD_DRYRUN_FILE DARKWATCH_REQUEUE_SPACING_S` |
| 6 | `.venv/bin/python tools/check_env.py` | أسماء `SITE_USERNAME` و`SITE_PASSWORD` و`SITE_REAL_BASE_URL` و`DISCORD_WEBHOOK_URL` بحالة SET (بدون قيم) | `MISSING`: عدّل `.env` بنفسك (Claude ما بيقراه). بدون `DISCORD_WEBHOOK_URL` التنبيهات ما بتوصل |
| 7 | `.venv/bin/python tools/check_system_deps.py` | كل البنود OK (playwright, chromium, tesseract, ...) | ثبّت الناقص حسب الرسالة (`playwright install chromium` مثلاً) |
| 7أ | **نسخة احتياطية كاملة لـ`data/` قبل أي تعديل** (فيها قاعدة التسريبات وملف الجلسة = أسرار، خليها خاصة): `mkdir -p ~/darkwatch_backups && tar -czf ~/darkwatch_backups/data_$(date +%F_%H%M).tgz data && chmod 600 ~/darkwatch_backups/*.tgz && tar -tzf ~/darkwatch_backups/data_*.tgz \| head` ، وبعدها نسخة قاعدة متسقة: `.venv/bin/python tools/backup_db.py --db data/darkwatch.db` | ملف `.tgz` يظهر محتواه (`data/darkwatch.db` ...) ونسخة جديدة بـ`data/backups/` مع `integrity ok` | الأرشيف فاضي/فشل: لا تكمّل لخطوة الترحيل |
| 7ب | **ترحيل القاعدة - تجربة جافة أولاً:** `.venv/bin/python tools/migrate_db.py --db data/darkwatch.db --check` | بيطبع **النواقص فقط ولا بيكتب شي** (قاعدة `data/darkwatch.db` القديمة من 2026-10-18 ناقصها مثلاً: جدول `image_review` وجدول `link_review` وعمود `leak_analysis.needs_reanalysis` وفهارس) | `--check` بيرمي خطأ: القاعدة تالفة؟ شغّل `sqlite3 data/darkwatch.db "pragma integrity_check"` وارجع للنسخة |
| 7ج | **الترحيل الفعلي:** `.venv/bin/python tools/migrate_db.py --db data/darkwatch.db` | بيكتب نسخة `data/backups/darkwatch-premigration-<وقت>.db` أولاً (mode 600) وبيضيف الناقص **فقط** (ما بيمسح ولا بيعدّل بيانات) | فشل: ارجع للنسخة (`cp` من `data/backups/...premigration...`) وبلّغ Claude |
| 7د | **تحقق من البنية بعده:** `.venv/bin/python tools/migrate_db.py --db data/darkwatch.db --check` و`sqlite3 data/darkwatch.db "pragma integrity_check; select name from sqlite_master where name in ('image_review','link_review');"` و`.venv/bin/python tools/preflight_window.py --db data/darkwatch.db --data-dir data \| grep -i schema` | `--check` فاضي (لا نواقص)، `ok` ثم `image_review` و`link_review`، وسطر `[OK] database schema is current` | ما زال في نواقص: أعد 7ج؛ لو استمر لا تفتح البوابة |
| 8 | `.venv/bin/python tools/backfill_real_site_ledger.py && wc -l data/real_site_requests.jsonl` | `nothing to do: 6 historical rows ...` ثم `6 data/real_site_requests.jsonl` | الملف ناقص/تالف: الأداة بتعيد بناءه (6 اتصالات تاريخية). **بدون هالسجل البايلوت بيرفض** |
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
| 16 | **التشغيل:** `.venv/bin/python tools/run_pilot.py` | يطبع أسطر الـledger ثم (بعد دقائق) ملخص عربي: `تسريبات انقرأت: N/3`، `طلبات مستخدمة: M/25` (documents فقط)، `سطور الـledger: ...`، `تنبيهات`، `الردود: مقفلة`، `البوابة: انسكّرت (PILOT_DONE.flag)`، `أشياء غير عادية: ما في` | `PILOT REFUSED:` + أسباب (بوابة مسكّرة/منتهية بعد 6 س، ledger ناقص، فلاغ، عدّاد مستعمل...): صلّح وأعد. أي قيمة بـ"أشياء غير عادية": اقرأها قبل أي خطوة |
| 17 | مراقبة السجل: `tail -f data/logs/monitor.log` | سطور دورة المونيتور بدون نص تسريب ولا URL | `blocked`/`captcha` بالسجل: **توقف كامل** (الخطوة 20) |
| 18 | إذا بدك توقف يدوياً: `Ctrl-C` على `run_pilot.py`، أو من نافذة ثانية `.venv/bin/python tools/run_monitor.py --stop` | بيسكّر البوابة ويكتب `PILOT_DONE.flag` حتى لو انقطع (SIGTERM/SIGHUP مغطّاة) | ما وقف: `--stop --force` (kill -9) فقط كآخر حل، وبعدها نفّذ الخطوة 21 للتأكد إن البوابة مسكّرة |
| 19 | تنبيه Discord وصلك | تنبيه "palestine leak | leak=N | score=..." (حد أقصى 5/ساعة و20/يوم، بدون نص) | ما وصل: `DISCORD_WEBHOOK_URL` ناقص أو خطأ؛ التنبيهات كلها بتنحفظ بجدول `alerts` وباللوحة |
| 20 | **حظر/كابتشا/403/429 من الموقع** | المونيتور بيوقف لحاله، بيكتب `data/BLOCKED.flag`، وبيرسل تنبيه حرج | **لا تحاول تتخطى ولا تعيد.** اترك الفلاغ، بلّغ Claude، راجع `data/logs/monitor.log`؛ الفلاغ بيحذفه المالك بس بعد فهم السبب |

## ج) بعد البايلوت (تتأكد وتراجع)

| # | الأمر | المتوقع | إذا فشل |
|---|---|---|---|
| 21 | `ls -a data \| grep -E 'PILOT'` | يظهر `PILOT_DONE.flag` ولا يظهر `PILOT_GATE_OPEN.flag` ولا `REPLY_ON.flag` | `PILOT_GATE_OPEN.flag` لسا موجود: `.venv/bin/python tools/open_pilot_gate.py --close` فوراً |
| 22 | `wc -l data/real_site_requests.jsonl` و`.venv/bin/python -c "from core import site_guard as s; print(s.ledger_total(s.config.DATA_DIR)); print(s.ledger_breakdown(s.config.DATA_DIR))"` و`.venv/bin/python tools/run_monitor.py --status` | **سطور الـledger مش قراءات**: المتصفح بيحمّل css/js مع كل صفحة، فتوقع **حوالي 15 سطر طلب لكل قراءة document** (البايلوت الأول: 5 documents = 74 طلب، سطور الرد ضعفهم). **ميزانية البايلوت (≤ 25) بتعدّ الـdocuments فقط** (`ledger_breakdown()['documents']` وعدّاد `pilot`)، والطلبات الفرعية لها مصيدة منفصلة (60 لكل صفحة، 3000 بالساعة، سطر `tripwire` بالـledger لو انقطعت). الـledger المكتوب قبل D-072 بدون نوع (`unknown_type`) | `documents` أكتر من 25، أو أي سطر `tripwire`، أو طلبات فرعية أكتر بكثير من ~15 لكل document: وقّف وراجع `resource_type`/`ts` |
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
