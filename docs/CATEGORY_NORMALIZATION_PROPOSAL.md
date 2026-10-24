# مقترح توحيد قيم `leak_analysis.category` (D-092) - dry-run فقط، ما انكتب ولا تغيير ببيانات

## القيم الحالية (من `data/darkwatch.db`، 14 صف تحليل، 9 قيم مختلفة)
| القيمة المخزّنة | العدد |
|---|---|
| `data_leak` | 4 |
| `data leak` | 3 |
| `service_advertisement`، `identity documents`، `hidden content only`، `financial_data_leak`، `educational_data_leak`، `data_broker_leak`، `data breach` | 1 لكل واحدة |
السبب: `category` نص حر بالـprompt (`SYSTEM_PROMPT`)، والموديل بيكتب بصيغ مختلفة (مسافة/شرطة سفلية/تفصيل زائد).

## الخياران
| الخيار | الإيجابيات | السلبيات |
|---|---|---|
| **A. قائمة مغلقة بالـprompt + validator** (الموديل يختار من قائمة؛ قيمة خارجها = رد غير صالح فينتقل للموديل التالي D-064) | البيانات نظيفة من المصدر | يزيد استدعاءات/فشل (موديلات احتياطية ضعيفة بتخرق القائمة)؛ يغيّر الـprompt (يلزم قياس قبل/بعد)؛ ما بيصلّح الصفوف القديمة |
| **B. طبقة تحويل بالكود** (`core/categories.normalize`) تُطبَّق بالتخزين وبالقراءة | حتمية، بلا استدعاءات إضافية، بتصلّح القديم، بتشتغل مع أي موديل | القيمة الخام بتضيع إذا كتبنا فوقها → نحتاج حفظها (عمود `category_raw` = تغيير schema بقرارك) أو نطبّقها وقت القراءة فقط |
**التوصية:** B أولاً وقت القراءة (لوحة + `evaluate.py`) بدون أي تغيير بالبيانات، ثم (بقرارك) عمود `category_raw` وتخزين القيمة الموحّدة، وبعدها A كتحسين اختياري بعد قياس.

## القائمة المقترحة (`core/categories.CATEGORIES`)
`data_leak`, `data_breach`, `credentials`, `financial_data`, `identity_documents`, `personal_data`, `educational_data`, `healthcare_data`, `data_broker`, `service_advertisement`, `hidden_content_only`, `other`.

## النتيجة بالـdry-run على القاعدة الحالية (`tools/normalize_categories.py`، قراءة فقط، لا `--apply`)
قبل: 9 قيم -> بعد: 8 (`data_leak` 7، والباقي واحدة لكل). تغيّر 3 فقط فعلياً: `data_broker_leak`->`data_broker`، `educational_data_leak`->`educational_data`، `financial_data_leak`->`financial_data`؛ و`data leak` (3) -> `data_leak` تغيير شكلي.
**حدود:** القواعد كلمات مفتاحية أولى-تطابق (ترتيب القواعد مهم)، وقيمة غير معروفة بتروح `other`. اختبارات: `tests/test_categories.py` (18).
