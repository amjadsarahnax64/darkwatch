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
| 10 | `.venv/bin/python tools/run_session.py --minutes 45 --leaks 5 --reads 40` (بيسألك `type yes to start:` كمان؛ الجلسة الأولى المقترحة؛ لتجربة سلوك الانتظار 30 دقيقة استعمل `--leaks 20` لأنو `--leaks 5` بتنهي الجلسة بعد الدورة الأولى: `docs/SESSION_WATCH_PROPOSAL.md`) | يطبع ledger ثم `session s...: up to 60 min...` ثم `monitor output: data/logs/session-<id>.log`؛ بيبقى شغّال لحد ما حد يوصل | `SESSION REFUSED:` + الأسباب: صلّح وأعد (لا بوابة/انتهت 6 س، ledger ناقص، فلاغ، قراءات مستعملة) |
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

---

# هـ) أول جلسة `--watch` حقيقية (90 دقيقة) - تحضير فقط، ما انشغّلت على الموقع الحقيقي

> **الحالة:** كل الأرقام تحت مشتقة من الكود (`core/config.py`, `core/monitor_cycle.py`, `core/scheduler.py`) ومن ledger الجلسة الأولى (`evidence/first_session_ledger_2026-10-24.md`: 12 قراءة = 181 سطر ledger). **`--watch` ما اشتغل ولا مرة على الموقع الحقيقي** (اختبرناه على mock و Chromium محلي فقط): كل رقم هون "متوقع" مش "مقيس". معدل ظهور تسريبات جديدة بالمنتدى **مجهول**؛ ممكن الجلسة كلها ما تخزّن ولا تسريب، وهاد نتيجة صحيحة مش فشل.
> الخطوات 1-6 من القسم (أ) كما هي (git نظيف، فلاغات، backup، `preflight_window.py --session`، `site_lock`). **الجلسة المحفوظة لازم تكون صالحة** (`--allow-relogin 0`).

## الأوامر بالترتيب (3 نوافذ terminal، كلها من `cd /home/Tesla/DarkWebProject/build_claude`)
> **التأكيد بـ`yes` (D-101/D-102) بيطبَّق على كل جلسة حقيقية بتبدأها `tools/run_session.py`** (الحرف اللاتيني `yes` بس: لوحة مفاتيح عربية/أي جواب ثاني/Ctrl-C/خطأ ترميز = لا، مع رسالة). **`tools/run_monitor.py --start --session <id>` على موقع حقيقي صار يرفض** إلا إذا انبدأ من `run_session.py` (سجل `SESSION_LAUNCH.json` + nonce + pid؛ حماية من الخطأ مش من حدا بيقدر يكتب بـ`data/`). `tools/run_pilot.py` لسا بدون تأكيد (البايلوت منتهي: `PILOT_DONE.flag`). الـ`--interval` بالتشغيل الحقيقي ما بينزل عن **1500 ثانية** (1500×0.8 = 1200 ث بأسوأ jitter؛ الافتراضي 1800 ±20% = 1440-2160). الـrehearsal على الـmock معفي.

| # | أي نافذة | الأمر | شو بيظهر / المتوقع |
|---|---|---|---|
| W1 | **نافذة 1** (الرئيسية) | `.venv/bin/python tools/open_pilot_gate.py --session` (تجربة جافة، دقائق) | بنود `[OK]` وآخرها `all checks green (dry run: nothing written; use --open)`. أي `[FAIL]` = وقّف |
| W2 | نافذة 1 | `.venv/bin/python tools/open_pilot_gate.py --session --open` (بدون `--allow-relogin`) | `SESSION GATE OPEN: ... session id: s...` (صالحة 6 ساعات) |
| W3 | **نافذة 2** | `.venv/bin/python tools/watchdog.py --db data/darkwatch.db` | سطر كل دقيقة `[ok]`/`[waiting]`؛ `[stale]` = المونيتور صامت |
| W4 | نافذة 1 | `.venv/bin/python tools/run_session.py --watch --minutes 90 --leaks 5 --reads 40 --plan` | يطبع الخطة (دقائق، دورات 3-4، سقف 5، قراءات 40، 6-8 قراءات متوقعة، relogin 0، ردود مقفلة) ثم `no refusal: the run would start (after the typed confirmation)`؛ أو `would be REFUSED: ...` فتصلّح. **ولا طلب** |
| W5 | نافذة 1 | `.venv/bin/python tools/run_session.py --watch --minutes 90 --leaks 5 --reads 40` | يعيد طباعة الخطة وبيسأل `type yes to start:`. اكتب `yes` فقط إذا الأرقام مناسبة؛ غير هيك `NOT CONFIRMED` وما بيصير ولا طلب. بعد yes: `WATCH session s...: ...` ثم `monitor output: data/logs/session-<id>.log` وبيضل شغّال |
| W6 | **نافذة 3** | `tail -f data/logs/session-<id>.log` (الـid من W5) ، وأحياناً `.venv/bin/python tools/run_monitor.py --status --db data/darkwatch.db` | أسطر الدورات (`cycle ok:` فيها `retrying`)، سطر `darkwatch.watch` لو الحارس تخطى شي؛ الدورة الأولى سطر `cycle ok:` فيه JSON `"watch": "baseline"` و`marked_seen` (مفيش thread) |
| W7 | نافذة 1 | **Ctrl-C مرة وحدة** إذا بدك توقف مبكراً (أو انتظر النهاية الطبيعية) | الملخص العربي ثم إغلاق البوابة؛ بعدها افحص حسب "شو تتأكد منه بعد الجلسة" |

## السقوف المقترحة ولماذا
| السقف | القيمة | السبب |
|---|---|---|
| `--minutes` | **90** | بتسمح بـ3 إلى 4 دورات (الدورة كل ~30 دقيقة ±20%). سقف المالك 240 |
| `--leaks` | **5** | أول جلسة صغيرة. وصول 5 تسريبات بينهي الجلسة (العدّ عبر الدورات) |
| `--reads` | **40** | تقدير الاستهلاك أقل بكثير (تحت)؛ 40 هامش أمان بيشمل إعادة محاولات الفاشل (كل إعادة قراءة). سقف المالك 200 |
| `--pages` | 1 (الافتراضي) | صفحة قائمة وحدة لكل دورة. سقف المالك 3 |
| إعادة الدخول | **0** | الجلسة بتنتهي إذا انتهت صلاحية الدخول (لا دخول آلي) |
| ميزانية الساعة/اليوم | 120 / 1500 (ثابتة بالكود) | بتنطبق فوق سقف الجلسة؛ الإعادات بتنعدّ فيها |

## القراءات المتوقعة لـ90 دقيقة (حساب من الكود، مش قياس)
- **كل دورة** = قراءة فحص جلسة + قراءة صفحة القائمة = **2 قراءة** (الدورة الأولى "baseline": هاتين فقط، **ولا موضوع بينجلب ولا بينخزن**؛ القائمة الحالية بتنعلّم "شوهدت").
- عدد الدورات: الأولى خلال 0-300 ثانية من البدء، وبعدها كل 24-36 دقيقة، يعني **3 إلى 4 دورات** بـ90 دقيقة. **شرط:** المونيتور ما وقف على نفس القاعدة خلال آخر ~36 دقيقة (غير هيك الدورة الأولى بتتأخر حتى ~36 دقيقة ويصيرو 2-3 دورات)؛ وما محسوب وقت الدورة نفسه (انتظار 2-5 ث لكل قراءة + التحليل).
- **بدون أي موضوع جديد: 6 إلى 8 قراءات document** (3×2 إلى 4×2).
- **كل موضوع جديد = +1 قراءة**؛ الموضوع الفاشل بينعاد بدورة لاحقة (مش فوراً)، حد أقصى 3 محاولات، وكل محاولة قراءة وبتنعدّ على سقف الجلسة والساعة واليوم (اختبار: `tests/test_watch.py::test_each_retry_...` و`::test_a_retry_stops_at_...`).
- أقصى معقول مع 5 تسريبات: حوالي 8 + 5 = **13** قراءة، مع فشلات وإعادات ممكن 20؛ وما بتتعدى 40 (السقف).
- **سطور الـledger**: حوالي 15 لكل قراءة (document + css/js فرعية + قفزات تحويل). يعني **حوالي 90 إلى 195** بدون تسريبات جديدة، وحتى ~195 مع 5 تسريبات (نفس رقم `--plan`). هاد تقدير من الجلسة الأولى (181 سطر/12 قراءة) مش ضمان؛ القفزات (redirect hops) بتزيد سطور بدون ما تزيد القراءات.

## شو سيطبع الملخص بالنهاية (بالعربي)
الجلسة (id)، المدة من 90، **تسريبات انقرأت N/5**، تسريبات اتحللت، **قراءات document N/40**، سطور الـledger (document + فرعي + مصائد)، سطر **وضع المراقبة**: كم موضوع علّمت "شوهد" بالدورة الأولى، عدد الدورات المسجلة، وكم موضوع تجاهله حارس الـtid (مع الملاحظة إنه افتراض من بياناتنا 12/12 مش ضمان)، تنبيهات، تسريبات تحتاج انتباه، "الردود: مقفلة"، "البوابة: انسكّرت (SESSION_DONE.flag...)"، سبب الإنهاء، و**"أشياء غير عادية"** (لازم "ما في").

## شو تتأكد منه بعد الجلسة
1. `ls data/*.flag`: `SESSION_DONE.flag` موجود، **لا** `SESSION_GATE_OPEN.flag`، `PILOT_DONE.flag` كما هو، لا `BLOCKED.flag` ولا `KILL_*`.
2. **قراءات document بالملخص بين 6 و~20** (وما تعدّت 40). إذا أكثر بكثير: وقّف وراجع الـledger.
3. تطابق الأرقام: الأمر بالخطوة 16 (`ledger_total` / `ledger_breakdown(phase='session:<id>')`) لازم يعطي نفس عدد document وسطور الملخص. وملف `data/real_site_requests.jsonl` زاد بنفس العدد (قبل الجلسة سجّل `wc -l`: كان 516 يوم 2026-10-24 ويزيد بالجلسات).
4. عدد الدورات بالملخص 3 أو 4 (أقل = الجلسة انتهت بالسقف أو بخطأ، أو تأخرت الدورة الأولى كما فوق؛ شوف سبب الإنهاء).
5. `grep -c "darkwatch.watch" data/logs/session-<id>.log` وسطور `tid guard`: إذا حارس الـtid تخطى مواضيع كتير مقابل المخزّن (تحذير بالسجل) راجع `watch_max_tid` (رقم أعلى شاذ يعمي الجلسة).
6. التسريبات الجديدة (إن وجدت): اللوحة، Needs attention، التسريبات "PARTIAL"؛ تأكد إنه ما في ردود (`site_interactions` فاضي لهالجلسة).
7. موضوع فشل جلبه: سطر `retrying` بسجل الدورة (`cycle ok:` بملف `data/logs/session-<id>.log`)؛ الملخص العربي ما بيطبعه. إذا بقي بعد 3 محاولات = تُرك (مذكور بالسجل)، مش مفقود بصمت.
8. خذ `backup_db.py` بعدها وابعت الملخص + `tail -50` من سجل الجلسة لـClaude.

## وقف الجلسة وحدها (لازم تعرفها قبل البدء)
`BLOCKED.flag` أو CAPTCHA أو 403/429 = توقف كامل. انتهاء الدخول مع `--allow-relogin 0` = الجلسة بتنتهي (مش خطأ). 3 دورات فاشلة متتالية = توقف وتنبيه. وصول 5 تسريبات أو 40 قراءة أو 90 دقيقة = نهاية طبيعية.
