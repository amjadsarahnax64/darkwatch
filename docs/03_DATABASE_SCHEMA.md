# تصميم قاعدة البيانات (SQLite) — `data/darkwatch.db`  [v2]

> **v2 (2026-10-08):** الأصل (13 جدول) محفوظ كما هو، مع إضافات القرارات اللاحقة. كل تعديل معلَّم `[v2 ...]` وسببه ومرجعه بـ `CHANGES_v2.md`. الأصل الحرفي: `../spec_additions/ORIGINAL_DOCS/docs_03_DATABASE_SCHEMA.md`.
> **ملفان وليس ملفاً واحداً:** `data/darkwatch.db` (هاد) + `data/rate_limiter.db` منفصل تماماً (جدول `site_rate_limiter` فقط، انظر آخر الملف).
> **ثلاث طبقات [v2 L4872-4889]:** (1) خام `raw_leaks` — القيم الأصلية المسحوبة ما بتتغيّر أبداً؛ (2) منظَّمة `leaks` + `leak_analysis` + الجداول الفرعية؛ (3) "عاجل" = **VIEW** على الطبقة 2 وليس جدولاً (انظر `urgent_leaks` بالأسفل).
> **جدولان تملكهما الإيجنتات:** `leak_images` و`leak_links` يُنشئهما ويرحّل بنيتهما `init_db()` الخاص بكل إيجنت (`agents/*/core/db_writer.py`)، وأعمدتهما الحقيقية أكثر مما هو مكتوب هون. البنّاء **لا** يُعيد تعريفهما؛ يكتب فقط ما يطابق العقد (`spec/CONTRACTS.md` C5) ويتحقق بتشغيل `init_db` الخاص بالإيجنتين على قاعدته (معيار P2.6).

## `sites`
| الحقل | النوع |
|---|---|
| id | INTEGER PK |
| name | TEXT |
| base_url | TEXT |
| requires_login | BOOLEAN |
| notes | TEXT |

## `sessions`
| الحقل | النوع |
|---|---|
| id | INTEGER PK |
| site_id | INTEGER FK → sites |
| storage_state_path | TEXT |
| created_at | DATETIME |
| expires_at | DATETIME |
| status | TEXT | -- valid / expired / unknown

## `leaks`
| الحقل | النوع | ملاحظات |
|---|---|---|
| id | INTEGER PK | |
| site_id | INTEGER FK → sites | |
| external_id | TEXT | معرّف الموضوع بالموقع = نفس `raw_leaks.source_post_id` (مفتاح dedup وسدّ الفجوة بعد الانقطاع) [v2 L5183,L5240] |
| raw_leak_id | INTEGER FK → raw_leaks | [v2 L4964] الربط بالطبقة الخام |
| title | TEXT | |
| description | TEXT | النص الظاهر، ويُحدَّث بالمخفي بعد الكشف إن وجد (الأصل الحرفي دائماً بـ`raw_leaks`، وهاد الحقل نسخة منظّمة) |
| actor | TEXT | اسم الناشر |
| published_at | DATETIME | |
| access_type | TEXT | points / paid / contact / direct_link |
| price_or_points | TEXT | |
| download_link | TEXT | يُسجَّل فقط، لا يُفتح تلقائياً |
| victim_country | TEXT | |
| victim_org | TEXT | |
| sector | TEXT | |
| record_count_estimate | TEXT | |
| raw_url | TEXT | |
| content_hash | TEXT | لكشف التكرار |
| hidden_content_status | TEXT | -- not_applicable / pending / queued / revealed / skipped_low_interest / failed (الأصل، مُعتمَد؛ بدل صيغة الثلاث حالات fetched/not_fetched/failed بنقاش L4964 لأن خطوات 15-17 تعتمد `queued`/`revealed`) |
| first_seen_at | DATETIME | |
| last_seen_at | DATETIME | آخر مرة تأكدنا فيها أن السجل لسه موجود/محدَّث بنفس الشكل |

## `leak_images`
| الحقل | النوع | ملاحظات |
|---|---|---|
| id | INTEGER PK | |
| leak_id | INTEGER FK → leaks | |
| image_path_or_url | TEXT | |
| found_in | TEXT | -- visible / hidden (وين انلقت: قبل الرد ولا بعده) |
| vision_text | TEXT | |
| vision_summary | TEXT | |

## `leak_links`
**كل رابط يظهر داخل نص المنشور نفسه (غير رابط التنزيل الرئيسي أو رابط الموضوع)** — يُسجَّل كنص فقط، **لا يُفتح أو يُجلب تلقائياً أبداً تحت أي ظرف** (قد يكون رابط تتبّع، فخ، أو exploit). انظر القاعدة الصارمة بـ `docs/02_TARGET_SITE_darkforums.md`.
| الحقل | النوع | ملاحظات |
|---|---|---|
| id | INTEGER PK | |
| leak_id | INTEGER FK → leaks | |
| url | TEXT | يُخزَّن كنص خام (plain text)، لا كـ hyperlink قابل للنقر بأي واجهة |
| found_in | TEXT | -- visible / hidden |
| status | TEXT | -- quarantined (افتراضي دائماً، لا يتغيّر تلقائياً) |
| discovered_at | DATETIME | |

## `leak_analysis`
تحليل واحد أو أكثر لكل تسريب — تحليل أولي سريع (preliminary) على النص الظاهر فقط، وتحليل كامل (full) بعد كشف المخفي إن حصل.
| الحقل | النوع | ملاحظات |
|---|---|---|
| id | INTEGER PK | |
| leak_id | INTEGER FK → leaks | |
| pass_type | TEXT | -- preliminary / full |
| category | TEXT | NULLABLE [v2 OPEN-3: نسخة JSON الجديدة ما ذكرتهم؛ نبقيهم اختياريين] |
| severity_score | INTEGER | 1-10، NULLABLE (نفس الملاحظة) |
| sector_tag | TEXT | |
| palestine_flag | BOOLEAN | |
| palestine_confidence | FLOAT | 0.0-1.0 |
| palestine_reasoning | TEXT | |
| israel_signal_flag | BOOLEAN | إشارة "إسرائيل" موجودة بالنص |
| israel_signal_confidence | FLOAT | 0.0-1.0 |
| geo_ambiguous | BOOLEAN | true إذا ظهرت إشارتا فلسطين وإسرائيل معاً بثقة متقاربة |
| geo_classification | TEXT | -- palestine / israel_only / ambiguous / not_applicable — يُحسَب تلقائياً حسب جدول القرار بـ `docs/02_TARGET_SITE_darkforums.md`، بدون أي تدخل بشري |
| related_leak_ids | TEXT | JSON array |
| countries | TEXT | [v2 L4950] JSON list — الدول المذكورة |
| companies_mentioned | TEXT | [v2 L4950] JSON list |
| data_types | TEXT | [v2 L4950] JSON list (emails, phones, ids...) |
| matched_watchlist_terms | TEXT | [v2 L4950] JSON list — أسماء canonical للتطابقات المؤكَّدة |
| summary | TEXT | [v2 L4950] |
| evidence | TEXT | [v2 L5630] **إلزامي بالتحليل العميق**: اقتباس من النص يستند عليه القرار |
| model_used | TEXT | [v2 PROPOSED] اسم الموديل اللي أنتج التحليل (للتتبع) |
| analyzed_at | DATETIME | |

## `geo_ambiguous_log`
سجل **سلبي وغير حاجز** (ليس تنبيهاً، لا يوقف أي معالجة) لأي تسريب انصنف `geo_classification = ambiguous`. يُراجَع اختيارياً بأي وقت مناسب، وباقي النظام يستمر بعمله عادي بغض النظر عن حالة هذا الجدول.
| الحقل | النوع |
|---|---|
| id | INTEGER PK |
| leak_id | INTEGER FK → leaks |
| created_at | DATETIME |
| reviewed_at | DATETIME | -- NULL إذا لسه ما انراجع، بدون أي تأثير وظيفي على أي شيء آخر |
| reviewer_note | TEXT |
| source | TEXT | [v2 PROPOSED L5636] classification / reply_decision — سبب التسجيل |
| palestine_confidence | FLOAT | [v2 PROPOSED] وقت التسجيل |
| israel_signal_confidence | FLOAT | [v2 PROPOSED] |
| evidence | TEXT | [v2 PROPOSED] |

## `palestine_deep_analysis`
| الحقل | النوع |
|---|---|
| id | INTEGER PK |
| leak_id | INTEGER FK → leaks |
| cause_analysis | TEXT |
| impact_analysis | TEXT |
| affected_entities | TEXT |
| created_at | DATETIME |

## `alerts`
تنبيهات على مستوى تسريب واحد (فلسطين) **أو** تنبيهات نظام عامة (حظر، انقطاع جلسة) — لذلك `leak_id` اختياري.
| الحقل | النوع | ملاحظات |
|---|---|---|
| id | INTEGER PK | |
| leak_id | INTEGER FK → leaks, NULLABLE | فارغ لتنبيهات النظام |
| alert_type | TEXT | -- palestine_leak / system_block / session_expired / captcha_detected / script_stopped [v2 PROPOSED L4606: طوارئ التشغيل فقط تروح لـDiscord؛ تنبيهات التسريبات للّوحة فقط] |
| severity | TEXT | -- normal / critical |
| message | TEXT | |
| created_at | DATETIME | |
| acknowledged | BOOLEAN | |

## `watchlist_terms`
| الحقل | النوع |
|---|---|
| id | INTEGER PK |
| term | TEXT |
| term_type | TEXT | -- domain / company / city / bank / keyword / university / hospital / government / telecom / currency / phone_prefix / israel_signal [v2 L7326-7480: فئات القائمة الموسَّعة؛ israel_signal فئة منفصلة لأغراض geo فقط] |
| canonical | TEXT | [v2 PROPOSED OPEN-5 L5551] الاسم الأساسي للكيان |
| aliases_json | TEXT | [v2 PROPOSED OPEN-5 L7464] JSON list للمرادفات؛ أي alias مطابق = تطابق مؤكَّد |
| language | TEXT | -- ar / en |

## `scrape_runs`
| الحقل | النوع |
|---|---|
| id | INTEGER PK |
| site_id | INTEGER FK → sites |
| mode | TEXT | -- backfill_list / reveal_queue / live |
| started_at | DATETIME |
| finished_at | DATETIME |
| leaks_found | INTEGER |
| leaks_new | INTEGER |
| status | TEXT | -- running / completed / halted_block / failed
| error_log | TEXT |

**[builder, D-080] من يكتب هالجدول (الكود الفعلي):**
* `mode='backfill_list'`: `core/backfill.py` (صف `running` بالبداية، وتحديث بـ`finally`).
* `mode='live'`: **كل دورة مراقبة حية** (`core/live_monitor.run_cycle`): صف `running` عند البداية، وبـ`finally` (حتى عند الـstop): `completed` أو `halted_block` (حظر/CAPTCHA) أو `failed` (أي شيء ثاني، والسبب بـ`error_log` كـJSON). `leaks_found` = عدد الجدد الموجودين بالدورة، `leaks_new` = المخزَّن فعلاً. `raw_leaks.scrape_run_id` للتسريبات الجديدة = رقم هالصف.
* عند بدء المونيتور (بعد أخذ القفل، فما في مونيتور حي غيره) أي صف `live` ما زال `running` = مونيتور مات (kill -9 / انقطاع كهرباء) فبيصير `failed` مع ملاحظة `stale` وبيتعبّى `finished_at`. صفوف الـbackfill ما بتنلمس.
* `reveal_queue`: مسموح بالـCHECK لكن **ما في كاتب إله حالياً** (طبقة الرد/كشف المحتوى لا تكتب هون).
* التسريبات اللي انخزنت قبل D-080 (مثلاً تسريبات البايلوت الأول الثلاثة) `scrape_run_id` عندها NULL ولا يُعاد ملؤها.

## `site_interactions`
تتبّع أي إجراء كتابة فعلي على الموقع (الردود لكشف المحتوى المخفي).
| الحقل | النوع | ملاحظات |
|---|---|---|
| id | INTEGER PK | |
| site_id | INTEGER FK → sites | |
| leak_id | INTEGER FK → leaks | |
| action_type | TEXT | -- reply |
| reply_variant | TEXT | [v2 PROPOSED] أي صيغة من الصيغ المحايدة الـ3-4 استُخدمت (لا تتكرر نفس الصيغة بنفس الموضوع، ولا يُرسل رد ثانٍ لنفس الموضوع أبداً) |
| performed_at | DATETIME | |
| status | TEXT | -- success / failed |

## `checkpoints`
جدول عام لحفظ نقطة التوقف لأي عملية طويلة (قابلة للاستئناف بعد انقطاع)، بدل ما كل عملية تحتاج حقول خاصة فيها.
| الحقل | النوع | ملاحظات |
|---|---|---|
| key | TEXT PK | مثلاً "backfill_list_last_page", "reveal_queue_last_leak_id" |
| value | TEXT | |
| updated_at | DATETIME | |


---

# [v2] جداول وعناصر مُضافة

## `raw_leaks`  — الطبقة الخام [v2 L4920-4947]
القيم الأصلية المسحوبة. **أعمدة المسحوب الظاهر (الأصل) لا تُعدَّل ولا تُحذف ولا تُستبدل أبداً.** الأعمدة الثلاثة الأخيرة المخصصة للمحتوى المخفي تُملأ لاحقاً بعد الرد (UPDATE لهالأعمدة فقط) — لأن جدول المالك نفسه يحتويها [v2 L4942-4944]. لا مسح ولا إعادة كتابة لأي عمود غيرها.
| الحقل | النوع | ملاحظات |
|---|---|---|
| id | INTEGER PK | |
| source_post_id | TEXT UNIQUE | معرّف المنشور بالموقع (مثل "t-55392")؛ فحصه بالقاعدة قبل أي معالجة؛ يُستخدم لسدّ الفجوة بعد الانقطاع |
| url | TEXT | |
| title_raw, body_text_raw, author_raw | TEXT | كما سُحبت |
| posted_at | DATETIME | تاريخ النشر الأصلي بالموقع |
| scraped_at | DATETIME | |
| download_link_raw | TEXT | يُسجَّل فقط |
| other_links_raw | TEXT | JSON list — كل الروابط الأخرى بالنص (تروح للحجر `leak_links`) |
| images_raw | TEXT | JSON list — صور داخل المنشور فقط (بدون avatars/UI) [v2 L3011] |
| views_count, replies_count | INTEGER | إن عرضها الموقع |
| content_hash | TEXT | |
| scrape_run_id | INTEGER FK → scrape_runs | |
| reply_status | TEXT | -- not_attempted / succeeded / failed (يُملأ لاحقاً) |
| hidden_body_text_raw | TEXT | يُملأ بعد الرد فقط |
| hidden_links_raw | TEXT | يُملأ بعد الرد فقط |
فهرس: `source_post_id` (فريد)، `content_hash`.

## `urgent_leaks` — VIEW (ليس جدولاً) [v2 L4984,L5339-5341]
```sql
CREATE VIEW urgent_leaks AS
SELECT l.*, a.geo_classification FROM leaks l
JOIN leak_analysis a ON a.id = (SELECT id FROM leak_analysis WHERE leak_id = l.id ORDER BY analyzed_at DESC, id DESC LIMIT 1)
WHERE a.geo_classification IN ('palestine','israel_only');
-- [v2 review] one row per leak = the LATEST analysis; israel_only shown in its own dashboard section, no banner/alert (decision 6)
```
(v2 OPEN-1: تصنيف geo بجدول `leak_analysis` كما بالأصل، والـVIEW يربطه بـ`leaks`. أحدث سجل تحليل لكل تسريب.) ملاحظة: الـVIEW يضم `palestine` و`israel_only` حسب قرار المالك (L4984)، لكن `israel_only` **لا تُنشئ `alerts` ولا معالجة إضافية** (02_TARGET_SITE). هل تظهر `israel_only` بقسم «عاجل» بدون تنبيه؟ سؤال مفتوح للمالك (تعارض L20447/L20648) — الافتراض: تظهر بالـVIEW فقط وبدون بانر.

## `model_health` [v2 L5861-5867]
| model | TEXT PK | |
|---|---|---|
| consecutive_failures | INTEGER | |
| status | TEXT | healthy / unhealthy |
| cooldown_until | DATETIME | |
| last_error | TEXT | [v2 PROPOSED] |
العتبات (v2 OPEN-8، مقترحة، لم يؤكدها المالك): دائرة قطع عند 5 فشل متتالي، cooldown حسب نوع الخطأ (للتصميم نفسه بـ`agents/image_agent/core/model_health.py`: 404 = فشلان/30 د، 402 = 3/30 د، 429 = 2/60 ث، 503-timeout = 3/2 د). تُسجَّل بـ`DECISIONS_LOCAL` عند الفيز 4. **ملف health منفصل عن ملف إيجنتات الصور/الروابط** (`DARKWATCH_MODEL_HEALTH_DB`).

## `data/rate_limiter.db` (ملف منفصل تماماً) [v2 L7164-7235]
```sql
CREATE TABLE IF NOT EXISTS site_rate_limiter (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  last_request_at REAL NOT NULL
);
-- صف وحيد؛ دور الطلب يُؤخذ داخل BEGIN EXCLUSIVE
```
السبب: يُقفل EXCLUSIVE آلاف المرات يومياً، ولو بنفس ملف `darkwatch.db` لحصل "database is locked" مع كتابات التحليل.

## ملاحظات تنفيذ
* وضع WAL + `busy_timeout` على `darkwatch.db` (عاملو الإيجنتين بيكتبوا بالتوازي).
* عدد الجداول بالـDB الرئيسية بعد v2: 13 (الأصل) + `raw_leaks` + `model_health` = 15، و`urgent_leaks` view، و`site_rate_limiter` بملفه. **[builder, D-036] صارت 16 جدولاً**: أُضيف `reply_claims` (انظر آخر الملف).
* لا تُنشأ: `sensitive_review_queue` (مرفوضة L3060)، ولا جدول `leak_link_scans` منفصل (مدمج بـ`leak_links` الخاص بالإيجنت).
* أسئلة مفتوحة تذهب لـ`OPEN_QUESTIONS_LOCAL.md` عند الفيز 2: OPEN-1 (مكان geo)، OPEN-2 (أعمدة V1 بـ`leaks` التي تبقى — الافتراض: كلها تبقى)، OPEN-3، OPEN-4 (أعمدة alerts الإضافية)، OPEN-5 (aliases)، OPEN-6/7 (أعمدة الإضافات)، OPEN-8.


---

# [builder additions, 2026-10-17] — everything below is implemented in `core/db.py` (see DECISIONS_LOCAL D-005..D-036)

**Tables: 16 in `darkwatch.db`** = 15 of the owner's schema (incl. `leak_images`/`leak_links` created by the agents' `init_db`) + `reply_claims`.

## `reply_claims` (new, D-036)
| column | type | note |
|---|---|---|
| site_id, thread_id | INTEGER, TEXT | PRIMARY KEY (site_id, thread_id) |
| leak_id | INTEGER | |
| claimed_at | DATETIME | |
Claimed atomically (INSERT OR IGNORE + rowcount) right BEFORE a reply is posted and never released: at most one reply attempt per thread, ever. A claim without a result in `site_interactions` means "maybe sent" = manual review, never an automatic retry.

## Columns added to existing tables
* `leaks`: `images_json` (image URLs of the visible post, never downloaded), `origin` ('live'|'backfill', default 'live'), `reply_layer` (a_confirmed | b_palestine | b_lenient | c_israel_only | archive), `needs_manual_attention` (BOOLEAN), `reply_note`.
* `watchlist_terms`: `hint_only` (generic multi-country names; D-009/D-034).
* `site_interactions`: `thread_id` + partial UNIQUE index (site_id, thread_id) WHERE action_type='reply' AND status='success'.
* `raw_leaks`: triggers make the scraped columns immutable; a duplicate `source_post_id` insert is skipped (rowcount 0).
* `checkpoints` stays key/value (page numbers live in the value, e.g. `backfill_list_last_page`).
