# ملاحظات تحديث وثائق الدكتور (Word) - ما يلزم يتغيّر

آخر تحديث: 2026-10-23 (D-071). **كل بند مشتق من الكود أو من ملف مذكور بجانبه**؛ ما في رقم من الذاكرة. اللي ما إله ملف: **NOT BACKED BY A FILE**.
هاد ملف للمالك ليعدّل عليه وثائق الدكتور؛ ما بيعدّل الوثائق نفسها.

## 1. قاعدة البيانات
| البند بالوثيقة القديمة | الواقع الحالي | المصدر |
|---|---|---|
| 13 جدول (الأصل) | **18 جدول + 1 view** (`urgent_leaks`) بالـDB الرئيسية. تم عدّها من `init_db()` على قاعدة جديدة: alerts, checkpoints, geo_ambiguous_log, image_review, leak_analysis, leak_images, leak_links, leaks, link_review, model_health, palestine_deep_analysis, raw_leaks, reply_claims, scrape_runs, sessions, site_interactions, sites, watchlist_terms | `core/db.py` (`SCHEMA` + جداول الإيجنتين) ؛ `docs/03_DATABASE_SCHEMA.md` سطر 235 بيقول 15 ثم 16 (D-036) |
| (غير مذكور) | الإضافات بعد الأصل: `raw_leaks`, `model_health` (v2)، `reply_claims` (D-036)، `image_review` (D-059)، `link_review` (D-067). `leak_images` و`leak_links` بيملكهم الإيجنتان (`init_db()` تبعهم)، مو بنية بنّاءنا | `core/db.py` ؛ `DECISIONS_LOCAL.md` |
| (غير مذكور) | عمود جديد `leak_analysis.needs_reanalysis` (D-064): 1 = النتيجة من موديل غير الأساسي | `core/db.py` |
| `site_rate_limiter` | بملف منفصل `data/rate_limiter.db`؛ وفي ملف ثالث `data/request_budget.db` (عدّادات العمر والسقوف) | `docs/03...` سطر 4 ؛ `core/request_budget.py` |
| (غير مذكور) | ملفات سجل خارج الـDB: `data/real_site_requests.jsonl` (D-065) و`data/model_calls.jsonl` (D-066) | `core/site_guard.py`, `core/model_ledger.py` |
| `urgent_leaks` | **VIEW مش جدول**: آخر صف تحليل لكل تسريب حيث `geo_classification` IN (`palestine`,`israel_only`). `israel_only` ما إله تنبيه ولا بانر (قرار 6) | `core/db.py` (آخر الـSCHEMA) |

## 2. سلسلة موديلات النص
| البند | الواقع | المصدر |
|---|---|---|
| ترتيب `04_LLM_MODELS.md` الأصلي: ultra, super, lightning, gpt-oss | **الفعلي (D-064): super (أساسي) -> ultra -> lightning -> gpt-oss**، بالأسماء الكاملة، والاسم المُرجَع لازم يطابق المطلوب (غير هيك = KILL_LLM_MISMATCH.flag) | `core/config.py` سطور 36-58 |
| (غير مذكور) | 429 ما بيتعاد على نفس الموديل؛ cooldown تصاعدي 30/60/120/180 ث (مخزّن بـ`model_health`)؛ أي تصنيف من موديل غير الأساسي = `needs_reanalysis=1` و`tools/requeue_degraded.py` (dry-run افتراضي) | `core/model_health.py` ؛ D-064/D-066 |
| سقف الاستدعاءات | 40 استدعاء لكل بورت لكل جلسة (`DARKWATCH_MODEL_CALL_CAP`) + سجل لكل استدعاء | `core/model_ledger.py` سطر 5 |
| **الحالة الحالية للموديلات (لقطة، مش حالة دائمة)** | حسب `data/model_calls.jsonl`: 9 استدعاءات كلها على 8080 بتاريخ 2026-10-23 (تشغيلين للـprobe): **super: 429 (مرتين)؛ ultra: 200 بنفس الاسم (مرتين)؛ lightning: 200 برد فاضي (مرتين)؛ gpt-oss: timeout 90 ث (مرتين)**. يعني الفعلي الشغّال هو ultra فقط بوقت الفحص | `data/model_calls.jsonl` ؛ `tools/text_model_probe.py` |
| الصور | الرؤية صارت على بروكسي ثالث **8082** (وسيط طرف ثالث، غير موثوق)؛ 8081 ميّت؛ allow-list الصور الحقيقية **فاضية** افتراضياً (D-060) فالصور الحقيقية ما بتروح لمزوّد | `core/site_guard.py` سطر 42 ؛ `core/config.py` ؛ D-060 |

## 3. حالة الفيزات
- الـtags الموجودة: `phase-1-done` ... `phase-13-done` (13 tag) + `phase-12-hardened` و`phase-12-hardened-2` (`git tag`).
- فيز 13 (دمج الإيجنتين): مكتمل ومنتظر **تأكيد المالك** (`RESUME.md`)؛ البايلوت **ما اشتغل** والبوابة **ما انفتحت** والموقع الحقيقي ما انلمس بعد 2026-10-17.
- فيز 14 (التقييم): **تحضير فقط** (`docs/EVALUATION_PLAN.md`, `tools/evaluate.py`)؛ ما بدأ فعلياً.
- ما بعد فيز 12: جولة hardening بـ6 عدسات (تقارير `../supervisor/HARDENING/`)، واكتشاف/إصلاح ثغرات D-047..D-053، ثم D-054..D-071.

## 4. حقيقي مقابل mock (لازم يكون واضح بالوثيقة)
| البند | الحالة |
|---|---|
| الموقع الحقيقي | **6 طلبات فقط، كلها 2026-10-17 (فيز 6)**: 5 قراءات صفحات (صفحة دخول، قائمة مجهولة، قائمة، صفحتي thread) + POST دخول واحد. الدخول الآلي اشتغل بدون 2FA. المصدر: `data/real_site_requests.jsonl`, D-023..D-025 |
| صفحات HTML الحقيقية | **5 ملفات منظَّفة** بـ`tests/fixtures/real_html/` (login_page, list_page_anonymous, list_page, thread_before_reply, thread_leak_unlock) - خارج git؛ صفحة "بعد الرد" ما انجلبت أبداً |
| كل الباقي (scraper، backfill، live، reply، dashboard، الإيجنتان) | مُختبر على **mock forum محلي** وبيانات اصطناعية؛ مفيش backfill/live/reply حقيقي |
| استدعاءات الموديلات الحقيقية | حقيقية على 8080 (نص) و8082 (رؤية) بصور **اصطناعية** فقط؛ أرقام الدقة بالأدلة (مثلاً "text accuracy 1.00") هي دقة توصيل مع موديل وهمي، مش دقة كشف (انظر `docs/TESTING_EVIDENCE.md`، E4 و`WHAT_WAS_FAKE.md`) |
| Tier2 للروابط (urlscan / Hybrid Analysis) و DNS | **ما اشتغلوا بشبكة حقيقية** (فاكس/معطّل بالاختبارات)؛ shortener وredirect ما بيكونوا benign أبداً (D-067) |

## 5. ضوابط أمان صارت جزء من التصميم (مش بالوثائق القديمة)
قيَم من `core/config.py` (أرقام الكود، مش من الوثائق):
- بوابة البايلوت موقّعة HMAC وتنتهي بعد **6 ساعات** (`PILOT_GATE_TTL_S`)؛ البايلوت: **3 تسريبات، 25 طلب قراءة، صفحة قائمة واحدة** (`PILOT_MAX_LEAKS/REQUESTS/PAGES`)؛ الردود OFF افتراضياً عند فتح البوابة (تحتاج `--with-reply`).
- صور: 3 لكل تسريب و9 إجمالي بالبايلوت (`IMAGE_MAX_PER_LEAK/TOTAL`)؛ الدخول الآلي: حد 3 فشل متراكم (`auth.MAX_LOGIN_ATTEMPTS`).
- قراءات: 120/ساعة و1500/يوم؛ ردود: 20/ساعة و120/يوم؛ Discord فلسطين: 5/ساعة و20/يوم.
- بعد البوابة المفتوحة: أي POST/PUT/PATCH/DELETE للمنتدى الحقيقي ممنوع إلا من طبقة الدخول أو الرد (D-068/D-069).
- سجلات لا تتعدّل: طلبات الموقع الحقيقي، واستدعاءات الموديلات.
- المنافذ المحمية (لا تكون هدف طلب أبداً): 8080, 8081, 8082, واللوحة 8090.

## 6. أرقام الفحص (من ملفات)
- آخر تشغيل كامل: **922 passed** (2026-10-23)، `acceptance --upto 13` 80/80 و`--phase 13` 22/22 (`docs/TESTING_EVIDENCE.md` القسم 3).
- بنود MANUAL للمالك لسا ما انفحصت: 5 بـ`--phase 13` (و37 بـ`--upto 13`).
- إيجنت الصور: patches 1-3 مطبّقة من المالك؛ إيجنت الروابط patch 4 (`agent_patches/link_shortener_policy.patch`) **غير مطبّق** (قرار المالك)، وطبقتنا (`core/link_policy.py`) بتفرض نفس القاعدة بالمقابل.

## 7. أشياء ما لازم تنكتب بالوثيقة كإنجاز
- "كشف دقته X%" على تسريبات حقيقية: **NOT BACKED BY A FILE** (ما في عيّنة حقيقية موسومة).
- "النظام شغّال على darkforums.as" أو "تم الرد": ما صار.
- "الموديلات الاحتياطية شغّالة": تجربة وحيدة بتقول lightning يرجّع رد فاضي وgpt-oss timeout (القسم 2).
