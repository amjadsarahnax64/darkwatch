# دليل الاستعلامات (SQL) للتحقق من ادعاءات التقرير

كل الاستعلامات للقراءة فقط. شغّلها هيك (من مجلد الدليل):

```bash
sqlite3 -readonly data/darkwatch.db
```
(لو الملف مضغوط: `gunzip -k data/darkwatch.db.gz` أولاً.) البيانات كلها **اصطناعية** (أسماء/هواتف/روابط مخترعة).

الجداول: `leaks` (التسريبات)، `leak_images` (صور + نتيجة ImageAgent)، `leak_links` (روابط + نتيجة LinkAgent)، `image_review` (مراجعة طبقتنا بعد العامل)، `alerts`.

## ١. سلامة الملف
```sql
PRAGMA integrity_check;            -- المتوقع: ok
PRAGMA foreign_key_check;          -- المتوقع: ما يرجع أي صف
```

## ٢. كل صورة إلها حالة نهائية (ما ضاعت ولا علقت)
```sql
SELECT status, COUNT(*) FROM leak_images GROUP BY status;                    -- فقط success و failed
SELECT COUNT(*) FROM leak_images WHERE status IS NULL OR status='in_progress'; -- المتوقع 0
SELECT COUNT(*) FROM leak_images i LEFT JOIN image_review r ON r.image_id=i.id WHERE r.image_id IS NULL; -- 0
```

## ٣. ما في صف تحلّل مرتين
```sql
SELECT leak_id, image_path, COUNT(*) FROM leak_images GROUP BY leak_id, found_in, image_path HAVING COUNT(*)>1; -- فاضي
SELECT MAX(attempts) FROM leak_images;                                          -- <= 3
SELECT leak_id, url, COUNT(*) FROM leak_links GROUP BY leak_id, found_in, url HAVING COUNT(*)>1;              -- فاضي
```

## ٤. ولا رابط benign
```sql
SELECT final_verdict, COUNT(*) FROM leak_links GROUP BY final_verdict;          -- unknown فقط (ما في benign). انتبه: unknown ≠ حكم؛ شوف ٦.ب
SELECT COUNT(*) FROM leak_links WHERE final_verdict='benign';                   -- 0
```

## ٥. روابط onion / i2p كلها للمراجعة اليدوية
```sql
SELECT quarantine_kind, COUNT(*), SUM(needs_manual_review) FROM leak_links WHERE quarantine_kind IN ('onion','i2p') GROUP BY 1;  -- العددين متساويين
```

## ٦. الروابط الخطرة انرفضت (وما انفتحت) — وأي الروابط ما انحكمت
```sql
-- ٦.ب: تفصيل الـ705: مرفوضة نهائياً / مراجعة يدوية / ما انحكمت (DNS غايب)
SELECT CASE WHEN quarantine_ok=0 AND COALESCE(retryable,0)=0 THEN 'مرفوض نهائياً'
            WHEN needs_manual_review=1 THEN 'مراجعة يدوية (onion/i2p)'
            WHEN retryable=1 THEN 'ما انحكم (retryable، DNS غايب) - verdict unknown ليس حكماً' ELSE 'غير ذلك' END AS الحالة, COUNT(*)
FROM leak_links GROUP BY 1;
```
```sql
SELECT quarantine_reason, COUNT(*) FROM leak_links WHERE quarantine_ok=0 AND COALESCE(retryable,0)=0 GROUP BY 1 ORDER BY 2 DESC;
-- blocked_ip_literal:..  blocked_hostname:localhost  disallowed_scheme:javascript|data|file  malformed_authority ...
SELECT COUNT(*) FROM leak_links WHERE urlscan_verdict IS NOT NULL OR hybrid_analysis_verdict IS NOT NULL;  -- 0 (ما في Tier2 ولا شبكة)
```

## ٧. unreadable ما بيصير "سلبي"
```sql
SELECT COUNT(*) FROM leak_images WHERE reason LIKE 'unreadable:%' AND (classification IS NOT NULL OR retryable<>0); -- 0
SELECT reason, COUNT(*) FROM leak_images WHERE reason LIKE 'unreadable:%' GROUP BY 1;
SELECT COUNT(*) FROM leak_images WHERE status='failed' AND retryable=1 AND classification IS NOT NULL;   -- 0
```

## ٨. الصور اللي استنفدت المحاولات اتخلّصت محلياً (أو انكتبت NOT ANALYSED)
```sql
SELECT r.status, r.signals, COUNT(*) FROM image_review r WHERE r.signals LIKE '%local_only_fallback%' OR r.signals LIKE '%not_analysed%' GROUP BY 1,2;
```

## ٩. إشارة فلسطين مقابل المتوقع (من الـCSV)
```bash
# الخطأ الموجب (FP) والسالب (FN) = الصفوف الفاشلة:
python3 - <<'PY'
import csv
rows=[r for r in csv.DictReader(open('results.csv',encoding='utf-8')) if r['kind'].startswith('image/') and r['actual'].startswith('success')]
c={'TP':0,'FP':0,'FN':0,'TN':0}
for r in rows:
    w='palestine_signal=1' in r['expected']; g='palestine_signal=1' in r['actual']
    c['TP' if w and g else 'FP' if g else 'FN' if w else 'TN']+=1
print(c)
PY
```
أو من القاعدة: `SELECT palestine_signal, COUNT(*) FROM leak_images WHERE status='success' GROUP BY 1;`

## ١٠. ولا عمود تحليل انكتب خارج العامل
هاد مش بيطلع من القاعدة لحاله، بيطلع من مقارنة بصمة الأعمدة قبل/بعد طبقاتنا:
```bash
python3 -c "import json;d=json.load(open('summary.json'));print(d['idempotency']['before']['worker_columns_sha256']==d['idempotency']['after']['worker_columns_sha256'], d['worker_columns_hash_equal'])"   # True True
```
ومن القاعدة: لا صف ناقص (`status` فاضي لكن نتيجته مكتوبة):
```sql
SELECT COUNT(*) FROM leak_images WHERE (status IS NULL OR status='in_progress') AND (extracted_text IS NOT NULL OR classification IS NOT NULL); -- 0
```

## ١١. مراجعة اللوحة: كل صورة/رابط محتاج انتباه موجود
```sql
SELECT status, COUNT(*) FROM image_review GROUP BY status;                       -- analysed / unreadable / rejected
SELECT COUNT(*) FROM leak_links WHERE needs_manual_review=1;                      -- نفس عدد الظاهر بصفحة Needs attention
SELECT COUNT(*) FROM leaks WHERE needs_manual_attention=1;
```

## ١٢. التعافي بعد SIGKILL (قاعدة kill/darkwatch.db)
```sql
SELECT status, COUNT(*) FROM leak_images GROUP BY status;     -- success فقط
SELECT status, COUNT(*), COUNT(DISTINCT url) FROM leak_links GROUP BY status;   -- 1500 رابط، كلهم status منتهي (مش بالضرورة محكومين: كثير منهم retryable بلا DNS)، بلا تكرار
```

## ١٣. السقوف (قاعدة caps/c.db)
```sql
SELECT leak_id, COUNT(*) FROM leak_images GROUP BY leak_id;    -- كل واحد <= 3
SELECT COUNT(*) FROM leak_images;                              -- <= 9
```
والسجل: `grep -c http caps/**/image_analysis_log.jsonl` (المتوقع 0: ما في URL).

## ١٤. النتائج صف بصف
```bash
column -s, -t < mismatches.csv | head       # الاختلافات فقط (expected != actual)
python3 -c "import csv,collections;c=collections.Counter((r['kind'].split('/')[0],r['pass']) for r in csv.DictReader(open('results.csv',encoding='utf-8')));print(c)"
```
