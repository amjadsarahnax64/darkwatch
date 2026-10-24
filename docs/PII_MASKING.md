# إخفاء البيانات الشخصية (D-094/D-097) - شو بيتخفّى وشو لأ

القاعدة الخام بالـDB **ما بتتغيّر**؛ الإخفاء على العرض (اللوحة) وعلى التصدير (`tools/export_leaks.py`) فقط. الافتراضي ON. الخام: `?raw=1` بصفحة التسريب، أو `DARKWATCH_MASK_PII=0`، أو `export_leaks.py --raw` (الملف 0600 وفيه بيانات حقيقية).

| النوع | الإخفاء |
|---|---|
| إيميل | `a***@e***.com` |
| كلمة سر | عمود اسمه password/passwd/pwd/secret في كتلة CSV/SQL (الأعمدة التالية بنفس الكتلة، حتى 3 أسطر فاصلة)؛ الحقل **بعد الإيميل مباشرة** بصفوف مفصولة بـ`, ; : |`؛ `password: x` |
| تاريخ ميلاد | عمود dob/birthday/birth؛ وأي تاريخ بدون وقت بسطر فيه إيميل (`****-**-**`) |
| IP | كل IPv4 وIPv6 صالح -> `[ip]` (ما عدا نسخة تسبقها `v` أو `version`) |
| هاتف | أي سلسلة 9 أرقام فأكثر (حتى لو لازقة باسم ملف)، يبقى آخر رقمين |
| بطاقة / IBAN / hash طويل | بطاقة تمرّ Luhn، IBAN، hex طوله 32-64 |
| **ما بيتخفّى (حدود معروفة)** | **أسماء الأشخاص بنص حر**، العناوين، اسم مستخدم بعمود غير مسمّى، تنسيقات غير مألوفة؛ طوابع الوقت والإصدارات وأرقام قصيرة (أقل من 9 خانات) بتنترك. الإخفاء استدلالي مش ضمان |

## Audit round D-099 (2026-10-24)
Added after the independent audit: linear-time matching on hostile text, passwords in SQL INSERT rows, JSON / key=value (quoted), `email<space|tab|:|pipe>password`, a line that is only `email token`, wider column names (pass*, pw, passcode, passwort, Arabic, bday, birth*), 2-column headers, quoted fields with the delimiter inside, dates of birth after dob/born words and month-name dates in e-mail rows, NUL stripped. Export cells starting with = + - @ get a leading `'`.
Still NOT masked: free-text person names, addresses, usernames in unnamed columns; a header separated only by spaces is not a column header (its rows are masked by the e-mail rules); prose such as "a@b.com: please" over-masks the next word.
