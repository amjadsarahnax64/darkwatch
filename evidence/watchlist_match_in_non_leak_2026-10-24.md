# تطابق watchlist مؤكد داخل منشور non-leak: شو بالضبط بيصير (من الكود + تشغيل اصطناعي، بدون أي تغيير)

مصدر: `core/leak_analyzer.py::analyze_leak` (القرار) و`core/palestine_pipeline.py` (التنبيه)، وتشغيل على قاعدة مؤقتة بموديل مبرمج: منشور "Paltel 0day exploit for sale" بفئة `service_advertisement` وتطابق watchlist مؤكد `paltel` (الأرقام أدناه من هالتشغيل).

| | الموديل يقول فلسطيني (0.92) | الموديل يقول غير فلسطيني (0.10) |
|---|---|---|
| صف `leaks` | `hidden_content_status = skipped_low_interest`, `reply_layer = archive` (كان رح يكون `queued / a_confirmed`؛ قاعدة non-leak بتبدّلها بعد القرار) | نفس الشي + `needs_manual_attention = 1`, `reply_note = "code sees Palestinian evidence (watchlist/.ps/+970) but the model label is not_applicable: review"` |
| `leak_analysis` | `geo = palestine`, `matched_watchlist_terms = ["paltel"]`, `category = service_advertisement` | `geo = not_applicable`, `matched_watchlist_terms = ["paltel"]` |
| تنبيه فلسطين (`alerts`) | **نعم**: `palestine_leak / normal` (+ تحليل عميق) لأنو التصنيف فلسطيني؛ ما علاقته بطابور الردود | **لا** تنبيه |
| صف `urgent_leaks` (قسم Urgent) | **نعم** (1) | لا |
| Needs attention / geo review | لا | **نعم**: بصفحة Needs attention، ومعه سطر `geo_ambiguous_log` (الأرضية القطعية L2-05: "الكود شاف دليل فلسطيني والموديل خالفه") |
| هل المالك يقدر يشوفه؟ | نعم: صفحة التسريب، قائمة التسريبات (فلتر geo/status)، Urgent، Alerts | نعم: Needs attention + Geo review + صفحة التسريب |

**الخلاصة:** "مؤرشف للطابور" = **طابور الردود فقط** (لا رد مستقبلي لكشف المحتوى المخفي على إعلان). التسريب نفسه مخزّن ومحلَّل ومرئي. تنبيه فلسطين مستقل ولا بيتأثر بفئة المنشور؛ وإذا الموديل خالف الكود (تطابق مؤكد لكن label غير فلسطيني) بيروح لـNeeds attention بدل ما يضيع. ما غيّرت شي.
