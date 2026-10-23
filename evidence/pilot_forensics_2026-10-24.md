# تقرير تحقيق: البايلوت الأول (2026-10-23 21:03-21:06Z = 2026-10-24 00:03-00:06 محلي) - قراءة فقط

كل رقم من ملف بيانات حقيقي موجود: `data/real_site_requests.jsonl`, `data/request_budget.db`, `data/darkwatch.db`, `data/model_calls.jsonl`, `data/PILOT_DONE.flag`, الكود. لا تعديل كود، لا اتصال، لا قراءة `.env`.

## ملخص
**الـ74 سطر ما هي 74 قراءة صفحة: هي 5 قراءات document (السقف عدّها صح) + حوالي 69 طلب فرعي (CSS/JS/XHR…) عدّها الـledger كلها لأنه بيسجّل كل طلب بيطلع من متصفح Chromium.** البايلوت ما خالف سقف الـ25 (استعمل 5). وقف بسبب إشارة stop (SIGINT/SIGTERM) أثناء التحليل بعد ما خزّن الـ3 تسريبات، مش بسبب السقف.

## 1) document مقابل sub-resource
- النوع (`resource_type`) **مش مسجّل بأي ملف** (الـledger فيه فقط event/id/ts/phase/purpose/method/host): نوع كل طلب = **NOT BACKED BY A FILE**.
- لكن العدد الكلي مثبت من 3 مصادر متطابقة: `request_budget.db`: `lifetime_counters pilot = 5`، `request_log` = 5 أسطر (read)، وجدول `real_host_requests` = 74 سطر (= 74 طلب بالـledger؛ 73 رد 2xx و1 رد 3xx، كل طلب إله رد).
- توزيع الـ74 على الـ5 قراءات (بمقارنة وقت كل شحنة بالـ`request_log` مع `real_host_requests`، 0 طلب قبل أول قراءة): 13 + 14 + 16 + 16 + 15. يعني ~15 طلب لكل صفحة، واحد منهم الـdocument والباقي (69) فرعي أو redirect.
- الـ5 قراءات = فحص الجلسة (1) + صفحة القائمة (1) + 3 مواضيع (3). لا POST ولا دخول (ما في أي POST بالـledger؛ الجلسة المحفوظة كانت صالحة).

## 2) السقف والتوقف
- `PILOT_MAX_REQUESTS=25` بيتعدّ **لكل قراءة document**: `rate_limiter.wait_turn("read")` -> `request_budget.charge_total("pilot")` مرة لكل `fetch_page` (`core/rate_limiter.py:49-55`). الطلبات الفرعية بتمرّ من route guard (`core/fetch.py` handler) وبتتسجّل بالـledger فقط، وما بتتعدّ بالسقف ولا بالـpacing. النتيجة: 5 من 25 استُعملت.
- الـpacing 2-5 ث **انطبق على الـdocument**: فواصل القراءات 5.77 / 5.27 / 2.91 / 5.83 ث (من `request_log`). الفاصل 1800 ث ما بينطبق: المونيتور بيشغّل أول دورة فوراً (`monitor_next_cycle_at` = وقت البدء)، والبايلوت صمم دورة واحدة.
- قراءات الموقع انتهت 21:05:07Z (22 ث بعد أول طلب 21:04:45Z) لأنو الدورة كلها = قراءة (قائمة صفحة وحدة + 3 مواضيع) وبعدين تحليل. المونيتور كمّل **تحليل النص داخل نفس الدورة** حتى 21:06:06Z.
- التوقف: `checkpoints.monitor_stop_reason = 'stopped: stop requested'` (21:06:07Z) و`PILOT_DONE.flag`: `reason: "run_pilot.py ended: stopped: stop requested"`. "stop requested" بتجي فقط من معالج SIGINT/SIGTERM (`core/scheduler.py:182`) أو `--stop`. **مين أرسل الإشارة: NOT BACKED BY A FILE** (ما في سجل). ما كان "finished: pilot complete" (ما وصلت الدورة لسطر `raise MonitorDone` بـ`core/monitor_cycle.py:38-41` لأنو التحليل جوّا `run_cycle` انقطع). ليس السقف (5<25) وليس حد التسريبات كسبب مباشر، مع إنو الـ3 تسريبات اتخزنت (`leaks`=3 = `PILOT_MAX_LEAKS`)، وكانت الدورة التالية رح تنتهي بـ`MonitorDone` لأنو `left == 0`.

## 3) صور/خطوط/ميديا
- الكود: `core/fetch.py:27` `ABORTED_RESOURCE_TYPES = {image, media, font, ping, websocket, eventsource, manifest, texttrack}` و`:93-95` داخل الـroute handler: `route.abort(); return` **قبل** `check_url_allowed` وقبل `note_real_request` -> الطلب المُجهَض ما بيطلع للموقع وما بيتسجّل بالـledger. فالـ74 كلهم **غير** image/media/font (حسب الكود).
- إثبات إنو هالسطر اشتغل فعلياً بالبايلوت: **NOT BACKED BY A FILE** (ما في سجل للمُجهَض). غير مباشر: `leak_images`=0 و`images_raw` للتسريبات الثلاثة = `[]`.
- **ما في اختبار** بالـtests بيتحقق إنو image/font بتتجهض (grep: ولا اختبار بيمرر resource_type=image/font للـhandler؛ فقط "xhr" و"document").
- بالمقابل: **stylesheet / script / xhr / fetch / other اتسمحوا للموقع الحقيقي** (مش بالقائمة). هاد التصميم الحالي مش "text-only" كامل: الصفحات حمّلت CSS وJS من مضيف المنتدى. ما في ملف يقول إنو القرار كان "نص فقط" على مستوى الشبكة؛ `D-061` بيقول "READ + ANALYSIS of text only" (يعني لا ردود ولا صور بالـpipeline).

## 4) التسريبات والتحليل
- `raw_leaks`=3، `leaks`=3 (live)، `leak_links`=3 (واحد لكل تسريب، status فاضي = بالطابور، ما اشتغل LinkAgent)، `leak_images`=0، `alerts`=0.
- `leak_analysis`=2: التسريب 1 (21:05:29) و2 (21:05:54)، كلاهما preliminary بموديل **ultra** (`needs_reanalysis=1` لأنو مش الأساسي). التسريب 3 (`t-106363`، body 202 حرف، `hidden_content_status=pending`) **بدون تحليل**.
- نداءات النموذج بالـledger (purpose `pipeline text analysis`، 5 call): super 429 -> ultra 200 (تسريب 1)؛ ultra 200 (تسريب 2، 25 ث)؛ super 429 -> **ultra call بدون result** (21:06:06Z) = الاستدعاء المقطوع بالـstop قبل ما يرجع رد. السجل بيكتب `call` قبل الطلب و`result` بعده؛ الانقطاع منع كتابة `result`. هالـcall بيُحسب بالسقف (السقف بيعدّ call فقط). (قبل البايلوت بـ20 دقيقة، 20:44Z، في كمان تشغيل لـ`text_model_probe.py`: 4 call + 4 result، هاي كانت من ضمن الـ17 سطر الجداد).
- التسريب 3 **محفوظ وآمن**: `raw_leaks` ما بيتحذف ولا بيتعدّل (triggers بـ`core/db.py`)، والصف بـ`leaks`. ما بيضيع: `leak_analyzer.run_preliminary` بياخد كل تسريب بدون تحليل preliminary (استعلام `NOT EXISTS ... pass_type='preliminary'` بـ`core/live_monitor.py`)، و`tools/run_analysis.py --db data/darkwatch.db` بيحللّه يدوياً (بيستدعي موديل حقيقي، فبيحتاج قرار المالك). المونيتور نفسه ما رح يعيد التحليل لأنو البايلوت منتهي (`PILOT_DONE.flag` + عدّاد 5 يرفض `run_pilot`).
- `model_health`: super بـcooldown لحد 21:07:06Z (انتهى). 

## 5) إصلاحات مقترحة (ما طُبّق شي)
| # | الإصلاح | bug أم design |
|---|---|---|
| F1 | سجّل `resource_type` (و`is_navigation`) بكل سطر ledger | **ثغرة مراقبة** (bug بالتوثيق/القياس): الدليل الحالي ما بيفرّق. ما بيغيّر أمان |
| F2 | أجهض `stylesheet/script/xhr/fetch/other` وضع نص فقط، أو على الأقل سجّل لكل نوع (مع الحفاظ على document) | **design** (قرار المالك): قد يكسر صفحات تعتمد JS/تحدّي Cloudflare؛ اختبرها على الـmock أولاً |
| F3 | عدّ منفصل: `document_reads` (السقف 25 الحالي) و`subrequests` بسقف خاص (مثلاً 30 لكل صفحة، والبايلوت 150) يوقف عند تجاوزه | **design gap**: السقف الحالي ما بيحمي من عدد الطلبات الكلي؛ الـledger عدّها 74 مقابل 5 |
| F4 | اختبار بيمرّر image/media/font للـroute handler ويتأكد abort + 0 سطر ledger | **bug (ثغرة اختبار)**: منطق الحماية الوحيد ضد الصور بلا اختبار |
| F5 | حد أدنى بين قراءتي document: موجود فعلاً (2-5 ث من `rate_limiter`) - ما بيلزم تغيير؛ للطلبات الفرعية لو أردت pacing لازم F3 | **design**: الـpacing على document فقط |
| F6 | نقل التحليل خارج الدورة (أو إنهاء الدورة بـ`MonitorDone` قبل التحليل) حتى يُكتب `PILOT_DONE` بسبب "pilot complete" وليس "stop requested"، وكتابة `result` بحالة `interrupted` للاستدعاء المقطوع | **bug صغير**: سبب الإنهاء مضلّل، و`call` بلا `result` |
