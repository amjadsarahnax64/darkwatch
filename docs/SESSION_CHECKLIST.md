# قائمة جلسة مراقبة بإشراف (بعد البايلوت) - بالعربي

> الجلسة = **قراءة + تحليل نص فقط**، الردود مقفلة. تُشغَّل بـ`tools/run_session.py` وبوابتها **منفصلة** (`SESSION_GATE_OPEN.flag`)؛ `PILOT_DONE.flag` **ما بينحذف ولا بينلمس**.
> **أول جلسة (اقتراح): جلسة أصغر** `--minutes 45 --leaks 5 --reads 40`، و**`--allow-relogin 0`** (الافتراضي): لا تجديد ولا دخول آلي؛ إذا انتهت الجلسة بتنتهي الجلسة بتنبيه. الجلسة المحفوظة لازم تكون موجودة وصالحة قبل البدء (الجلسة الإشرافية ما بتسجّل دخول لحالها بدون `--allow-relogin 1`). التجديد (D-086): `docs/AUTO_RELOGIN_PROPOSAL.md`.
> الحدود (كلها بالكود، وسقوفها بـ`core/config.py`): مدة 60 دقيقة (أقصى 240)، تسريبات جديدة 10 (أقصى 50)، قراءات document 60 (أقصى 200)، صفحات قائمة لكل دورة 1 (أقصى 3). المصائد الفرعية (60 لكل صفحة، 3000 بالساعة) شغّالة دائماً.
> للتحضير العام (نسخ احتياطي، الباتشات، `.env`، البروكسيات) استعمل **`docs/PILOT_CHECKLIST.md` الخطوات 1-12** كما هي؛ هون بس اللي بيختلف. كل الأوامر من `cd /home/Tesla/DarkWebProject/build_claude`.
> إذا أي خطوة فشلت: **وقّف**، وشوف عمود "إذا فشل".

## أ) قبل الجلسة
| # | الأمر | المتوقع | إذا فشل |
|---|---|---|---|
| 1 | `git status --short; git log -1 --oneline` | فاضي (ما في تعديلات) | تعديلات: لا تكمّل |
| 2 | `ls data/*.flag` | `PILOT_DONE.flag` موجود (طبيعي، **لا تحذفه**). ما في `BLOCKED.flag` ولا `KILL_*.flag` ولا `REPLY_ON.flag` ولا `SESSION_GATE_OPEN.flag` قديم | `BLOCKED/KILL`: اقرأ سببه واحذفه بنفسك بعد ما تفهمه. `REPLY_ON.flag`: احذفه (الجلسة ما بتردّ) |
| 3 | `curl -s http://127.0.0.1:8080/v1/models` | JSON (ما تلمس البروكسي؛ لو مش شغّال التحليل بيتأجل والتسريبات بتنخزن) | البروكسي واقف: كمّل بـ`--no-analysis` فقط لو بدك قراءة بلا تحليل (أو أجّل) |
| 4 | `.venv/bin/python tools/backup_db.py --db data/darkwatch.db` | `backup` + `integrity ok` | لا تكمّل بدون نسخة |
| 5 | `.venv/bin/python tools/preflight_window.py --db data/darkwatch.db --data-dir data --session` | كل السطور OK/WARN وآخرها `READY`؛ سطر **"saved session looks usable offline (age N days...)"**؛ سطر "PILOT_DONE.flag present ... not touched" | **`FAIL ... no saved session file / corrupt / no login cookie / expired`**: الجلسة الإشرافية ما بتسجّل دخول لحالها؛ سجّل دخول يدوي `.venv/bin/python scripts/login_manual.py` (بنافذة ظاهرة)، أو افتح بوابة الجلسة بـ`--allow-relogin 1` (بيصير WARN وبتسمح بدخول واحد). ملاحظة: الفحص **بدون شبكة**؛ قبول السيرفر للجلسة بيتأكد بأول طلب، ولو رفضها بتنتهي الجلسة فوراً مع `--allow-relogin 0` |
| 6 | `bash ../scripts/site_lock.sh status` | `free` | محجوز/BLOCKED: لا تكمّل |
| 7 | **تجربة جافة:** `.venv/bin/python tools/open_pilot_gate.py --session` | `[OK]` لكل البنود + `all checks green (dry run: nothing written; use --open)` (بيشغّل `acceptance --upto 13`: دقائق) | `[FAIL]`: صلّح؛ `GATE STAYS CLOSED` |
| 8 | **افتح بوابة الجلسة (إنت بس):** `.venv/bin/python tools/open_pilot_gate.py --session --open` (للجلسة الأولى بدون `--allow-relogin`؛ لاحقاً `--allow-relogin 1` بيسمح بتجديد واحد) | `SESSION GATE OPEN: ... | session id: s2026...` (6 ساعات) | — |
| 9 | **بنافذة ثانية:** `.venv/bin/python tools/watchdog.py --db data/darkwatch.db` (أو `--once --dry-run` للتجربة) | سطر كل دقيقة `[ok]`/`[waiting]` | `[stale]` = المونيتور صامت (انظر ج) |

## ب) أثناء الجلسة
> **وضع `--watch` (D-092):** `tools/run_session.py --watch --minutes 90 --leaks 5 --reads 40`: الدورة الأولى بتقرأ صفحة القائمة وبتعلّم صفوفها "شوهدت" **بدون جلب أي موضوع وبدون تخزين** (قراءتان فقط: فحص + قائمة)؛ كل ~30 دقيقة دورة جديدة بتخزّن **فقط** المواضيع الجديدة؛ سقف التسريبات بيتعدّ عبر الدورات وبينهي الجلسة؛ نفس الحراس والسقوف. **الثمن:** المواضيع اللي علّمتها "شوهدت" ما بتنخزن (ثقب بالقاعدة)؛ ومعدل ظهور الجديد مجهول، فجلسة قصيرة ممكن ما تخزّن شي. بدون `--watch` الجلسة بتخزّن الأحدث فوراً (سلوك الجلسة الأولى). **حارس الـtid (D-098):** بوضع watch، موضوع رقمه (tid) مش أعلى من أعلى رقم معروف بيُتجاهل (مواضيع قديمة ارتفعت بردّ)؛ العدد بالملخص والسجل. افتراض من بياناتنا مش ضمان.
| # | الأمر | المتوقع | إذا فشل |
|---|---|---|---|
| 10 | `.venv/bin/python tools/run_session.py --minutes 45 --leaks 5 --reads 40` (الجلسة الأولى المقترحة؛ لتجربة سلوك الانتظار 30 دقيقة استعمل `--leaks 20` لأنو `--leaks 5` بتنهي الجلسة بعد الدورة الأولى: `docs/SESSION_WATCH_PROPOSAL.md`) | يطبع ledger ثم `session s...: up to 60 min...` ثم `monitor output: data/logs/session-<id>.log`؛ بيبقى شغّال لحد ما حد يوصل | `SESSION REFUSED:` + الأسباب: صلّح وأعد (لا بوابة/انتهت 6 س، ledger ناقص، فلاغ، قراءات مستعملة) |
| 11 | بنافذة ثالثة: `tail -f data/logs/session-<id>.log` و`.venv/bin/python tools/run_monitor.py --status --db data/darkwatch.db` | أسطر دورات المونيتور، وقراءات document بالزيادة | `cycle failed`: اقرأ السبب؛ 3 فشلات متتالية = توقف + تنبيه |
| 12 | اللوحة `http://127.0.0.1:8090/monitor` | قراءات الجلسة، سطور الـledger = documents + فرعي (حوالي 15 لكل صفحة)، عدّاد المصائد | عدّاد مصائد > 0: عادي لو صفحة ثقيلة؛ كتير: وقّف وراجع |
| 13 | **إيقاف نظيف:** Ctrl-C بنافذة `run_session` (مرة وحدة) | التحليل الجاري بينقطع بنظافة (`interrupted` بالـledger، والتسريب بالطابور مع ملاحظة بـ"Needs attention")، ثم الملخص | لا تضغط مرتين ولا `kill -9` إلا للضرورة: بعده البوابة بتضل مفتوحة (انظر ج) |

## ج) إذا وقف شي
| الحالة | شو تعمل |
|---|---|
| `[stale]` من الـwatchdog + تنبيه Discord | افحص `tail data/logs/session-<id>.log`. إذا المونيتور مات (kill/كراش): `.venv/bin/python tools/open_pilot_gate.py --session --close` **لإغلاق البوابة**، وبعدين راجع. القاعدة تتحدث لحالها (الصف `running` بيصير `failed` stale عند التشغيل التالي) |
| `BLOCKED.flag` / CAPTCHA / 403 / 429 | **توقف كامل**. ما تحذف الفلاغ قبل ما تفهم السبب. الجلسة بتنسكّر لحالها |
| `session_expired` (انتهاء وسط الدورة) | تنبيه بدون `BLOCKED.flag`؛ الدورة بتنتهي والجلسة بتكمّل للدورة التالية، وهناك: مع `--allow-relogin 0` بتنتهي الجلسة (`stopped: the session expired and may not be renewed`)؛ دخول يدوي: `scripts/login_manual.py` ثم جلسة جديدة. الانتهاء الثاني بنفس الجلسة = حظر (قاعدة التصنيف) |
| فشل التجديد (2FA / CAPTCHA / كلمة سر مرفوضة / شبكة) | توقف كامل بدون محاولة ثانية (`session renewal failed`)؛ الجلسة المحفوظة القديمة ما انلمست (نسخ `.bak-*` بجانبها 0600 لو تم تبديل) |
| وصلت حدّاً (`finished: session complete` / `قراءات document N/N` / المدة) | طبيعي: الملخص بيطبع الأرقام وبيكتب `SESSION_DONE.flag` |
| ما انكتب الملخص / فشل `SESSION_DONE.flag` | `.venv/bin/python tools/open_pilot_gate.py --session --close` |

## د) بعد الجلسة
| # | الأمر | المتوقع | إذا فشل |
|---|---|---|---|
| 14 | `ls data/*.flag` | `SESSION_DONE.flag` موجود، **لا** `SESSION_GATE_OPEN.flag`، و`PILOT_DONE.flag` كما هو | البوابة لسا مفتوحة: `... --session --close` |
| 15 | الملخص العربي المطبوع | أرقام الجلسة (مدة، تسريبات، تحليل، document، سطور ledger، تنبيهات) و"أشياء غير عادية: ما في" | أي بند غير عادي: اقرأه قبل أي جلسة ثانية |
| 16 | `.venv/bin/python -c "from core import site_guard as s; print(s.ledger_total(s.config.DATA_DIR)); print(s.ledger_breakdown(s.config.DATA_DIR, phase='session:<id>'))"` | الأرقام بتطابق الملخص | تعارض: وقّف وبلّغ |
| 17 | `.venv/bin/python tools/backup_db.py --db data/darkwatch.db` ثم راجع اللوحة (Alerts، Urgent، Needs attention، التسريبات "PARTIAL") | نسخة جديدة؛ تسريبات جديدة وتحليلاتها | — |
| 18 | `.venv/bin/python tools/evaluate.py --source-kind real --db data/darkwatch.db` | بانر REAL وأرقام التشغيل (دقة/استرجاع **NOT COMPUTABLE** بدون labels) | — |
| 19 | أرسل لـClaude: الملخص + `tail -50 data/logs/session-<id>.log` + `data/logs/watchdog.log` | تقرير الجلسة | — |

**ملاحظة:** جلسة ثانية = تفتح بوابة جلسة جديدة (id جديد). قراءات الجلسة بعدّاد خاص `session:<id>`، فما في أي `--reset-pilot` ولا حذف لـ`PILOT_DONE.flag` بأي مرحلة.
