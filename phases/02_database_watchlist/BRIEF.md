# Phase 02 -- Database and watchlist seed (steps 5-6)

Goal: 15 tables + urgent view in darkwatch.db (WAL), raw_leaks scraped columns immutable, checkpoints, seed_watchlist from config/watchlist.yaml, agents' init_db compatible.
Basis: 03_DATABASE_SCHEMA v2; steps 5-6.

Exit criteria: `bash ../scripts/phase_section.sh 2` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 2`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
init_db also loads both agents' core/db_writer.py BY PATH and calls their init_db (leak_images/leak_links are NOT yours). Write at least one offline pytest (check G14). Step 6: config/watchlist.yaml from spec/project_docs/seed/watchlist_content_approved.md; COUNT(*) of watchlist_terms must equal the yaml item count. Create acceptance_hooks.py from the template (hooks listed in its header). Tables: 11 yours + raw_leaks + model_health + (leak_images, leak_links created by the agents' init_db) = 15, plus view urgent_leaks. checkpoints(key,value,updated_at) as in doc 03 is accepted by P2.2 (a page column is optional). View urgent_leaks must show ONE row per leak using the LATEST leak_analysis row (use a correlated subquery on analyzed_at DESC,id DESC), not a plain join. Watchlist: config/watchlist.yaml has `items:`; one entry = one canonical item with `type`, `name`, `aliases`; N2.M0 compares COUNT(*) of watchlist_terms with the number of entries (aliases go in aliases_json). Only company|bank|university|hospital|government|telecom entries with a distinctive name can be a 'confirmed' match; domain|phone_prefix|currency|keyword|city only feed the LLM context. Match on token boundaries after normalization; generic words alone (e.g. 'national bank', 'جوال') never confirm. Leaks.id maps to the agents' leak_id as str(leaks.id). Doc 03 is silent on a few columns: decide, log in DECISIONS_LOCAL, do not stop.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 5 — قاعدة البيانات
اكتب `core/db.py`: إنشاء `data/darkwatch.db` وكل الجداول من `docs/03_DATABASE_SCHEMA.md` (بما فيها `checkpoints` و`site_interactions`).
**تحقق:** `sqlite3 data/darkwatch.db ".tables"` يُظهر كل الجداول.

> [v2] أنشئ 15 جدولاً + view حسب `03_DATABASE_SCHEMA.md` v2 (بما فيها `raw_leaks` و`model_health`)، WAL. (`rate_limiter.db` المنفصلة تُنشأ بفيز 3 مع الـlimiter.) حقق أن `init_db`/`insert_discovered_*` للإيجنتين تعمل على قاعدتك (طبّق بتحميل الملفات بالمسار لا بالاستيراد). `.tables` يعرض الجداول؛ والتحقق من الـVIEW.

### الخطوة 6 — تعبئة قائمة المراقبة
اكتب `scripts/seed_watchlist.py`: يقرأ `config/watchlist.yaml` ويعبّي جدول `watchlist_terms`.
**تحقق:** `SELECT COUNT(*) FROM watchlist_terms` يرجع عدد مطابق لعدد العناصر بملف الـ yaml.

> [v2] التطبيع (`normalize.py`) يُطبَّق على المصطلحات والنص. المحتوى المعتمد من المالك: `seed/watchlist_content_approved.md` (مدن، بنوك، جامعات، اتصالات، جهات حكومية، نطاقات، بادئات هاتف، عملة، فئة `israel_signal` منفصلة). aliases = تطابق مؤكَّد؛ rapidfuzz ≥ 85% تلميح فقط.

## Criteria

| P2.1 | HOOK | init_db hook builds the tiered schema: raw_leaks, leaks, leak_analysis, leak_images, leak_links, geo_ambiguous_log, site_interactions, a checkpoint table | ARCH s3, DECISIONS (3-tier DB), s11.2 (queue tables) |  |
| P2.2 | HOOK | key columns exist: raw_leaks.source_post_id, leak_analysis.leak_id + geo_classification, site_interactions has thread/variant/time columns, checkpoint has a page column | ARCH s3 (source_post_id gap catch-up; geo_classification), DECISIONS (replies recorded in site_interactions) | F6,F9 |
| P2.3 | HOOK | indices: raw_leaks.source_post_id, leak_analysis.geo_classification, leak_analysis.leak_id | ARCH s3 (gap catch-up walks back to a known source_post_id; 'urgent' filters geo_classification) | F6 |
| P2.4 | HOOK | 'urgent' is a VIEW over geo_classification IN (palestine, israel_only), not a table | ARCH s3; DECISIONS ('urgent' = view only) | F7 |
| P2.5 | AUTO | raw_leaks scraped columns are never UPDATEd/DELETEd/REPLACEd (only reply_status, hidden_body_text_raw, hidden_links_raw may be updated) | ARCH s3, DECISIONS ('raw_leaks never modified'); see OPEN_QUESTIONS Q-RAW (hidden content) |  |
| P2.6 | HOOK | main schema is compatible with both agents' db_writer (init_db + insert_discovered_* work on it; image insert idempotent) | ARCH s10-s11.2 |  |
| P2.7 | HOOK | main DB uses WAL journal mode (concurrent worker writers) | ARCH s10 (workers write concurrently); agents use WAL |  |
| P2.M1 | MANUAL | Owner reviews the 3-tier design (raw / leaks+leak_analysis / views) and site_interactions semantics | DECISIONS (3-tier DB) |  |
| P2.M2 | MANUAL | Owner confirms phase 2 | ARCH s2 |  |
| N2.M0 | MANUAL | watchlist_terms row count equals the item count of config/watchlist.yaml (seeded from the approved content file) | review item 12 / step 6 |  |

