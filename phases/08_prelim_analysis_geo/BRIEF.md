# Phase 08 -- Preliminary analysis, geo and reply filter (step 15)

Goal: Arabic normalization, watchlist (alias=confirmed, fuzzy=hint), preliminary LLM pass on ALL leaks, geo thresholds 0.70/0.30, ambiguous log, queued decision.
Basis: step 15; F7, F8.

Exit criteria: `bash ../scripts/phase_section.sh 8` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 8`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Owner decision 16: israel_only leaks ALSO become queued (reply reveals hidden content so the full analysis can confirm or refute a Palestine link); reply wording/automation per decision 15. hidden_content_status values: not_applicable (no hidden part), pending (hidden part present, not analysed yet), queued, revealed, skipped_low_interest, failed. Reply-queue order: confirmed watchlist match first, then LLM-lenient picks, then israel_only. Geo labels: palestine | israel_only | ambiguous | not_applicable (no Israel signal and conf < 0.70 = not_applicable, NOT ambiguous).

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 15 — التحليل الأولي (preliminary) على كل الأرشيف
اكتب `core/leak_analyzer.py` (مسار `pass_type=preliminary`)، مستعيناً بـ `watchlist_terms` كسياق مساعد بالـ prompt. شغّله على 5-10 تسريبات أولاً للمراجعة اليدوية، ثم على كل السجلات. يحدد:
- أي تسريب يصير `hidden_content_status = queued` حسب الخطورة/احتمال فلسطين.
- `israel_signal_flag`, `geo_ambiguous`, و`geo_classification` — يُحسَب تلقائياً حسب جدول العتبات بـ `docs/02_TARGET_SITE_darkforums.md` (palestine / israel_only / ambiguous)، **بدون أي توقف أو انتظار**. الحالة `ambiguous` فقط تُسجَّل بـ `geo_ambiguous_log` كسجل سلبي.
**تحقق:** كل تسريب له سجل `leak_analysis` بـ `pass_type=preliminary` مع `geo_classification` محسوبة. جرّب عيّنة فيها ذكر "إسرائيل" واضح بدون فلسطين → يجب أن تنصنف `israel_only` وتنتهي بدون أي تنبيه أو توقف. جرّب عيّنة فيها فلسطين وإسرائيل معاً بثقة متقاربة → يجب أن تنصنف `ambiguous` وتُسجَّل بـ `geo_ambiguous_log`، مع استمرار الزحف والتحليل على باقي التسريبات بدون أي انقطاع.

> [v2] **فلتر الرد طبقتان** (انظر 02 v2): تطابق watchlist مؤكَّد = queued آلياً؛ غامض ⇒ LLM متساهل. الموديل: `nemotron-3-super-120b-a12b` عبر السلسلة. العتبات ثوابت مسمّاة `0.70/0.30`. الغامض بصمت لـ`geo_ambiguous_log`؛ `israel_only` ينتهي بلا تنبيه [قرار 16: لكنه يدخل queued ويُردّ عليه لكشف المخفي؛ يُعاد تصنيفه palestine مع تنبيه إن ثبت].

## Criteria

| P8.1 | HOOK | normalize_text: alef variants -> ا, ة -> ه, ى -> ي, diacritics stripped, lowercase | ARCH/DECISIONS (watchlist normalization) | F8 |
| P8.2 | HOOK | watchlist: alias = confirmed match; fuzzy >= 85% = hint only (never confirmed) | ARCH/DECISIONS (watchlist aliases + fuzzy hint) | F8 |
| P8.3 | AUTO | context signals (.ps, +970, shekel sign, West Bank, Gaza) are handled in code and Israel signals are a separate category | ARCH/DECISIONS (context signals feed the LLM; Israel signals separate) | F8 |
| P9.1 | HOOK | geo_classify thresholds: palestine >= 0.70; israel_only when Israel signal and Palestine <= 0.30; ambiguous when Israel signal and 0.30 < conf < 0.70; no Israel signal and < 0.70 = not_applicable | ARCH/DECISIONS (fixed-threshold geo classification) | F7 |
| P9.2 | HOOK | ambiguous results are written silently to geo_ambiguous_log (and only ambiguous ones) | ARCH/DECISIONS (geo_ambiguous_log) | F7 |
| P9.5 | AUTO | geo thresholds 0.70 and 0.30 appear as named/numeric constants (no hidden magic) | ARCH/DECISIONS (fixed thresholds) | F7 |
| N8.MC | MANUAL | Owner confirms phase 8 (preliminary analysis, geo classification and reply filter on fixtures/mock) | ARCH s2 |  |

