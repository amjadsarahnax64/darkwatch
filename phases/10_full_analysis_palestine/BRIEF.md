# Phase 10 -- Full analysis and Palestine pipeline (steps 20, 22)

Goal: Full pass on revealed leaks (evidence required), palestine_deep_analysis + alerts only for geo=palestine; israel_only ends silently.
Basis: steps 20, 22.

Exit criteria: `bash ../scripts/phase_section.sh 10` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 10`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Owner decision 16: after the FULL pass on a revealed israel_only leak, if Palestine confidence >= 0.70 reclassify to palestine, run the Palestine pipeline and raise the alert; otherwise it stays israel_only, silent. Test it on the mock. One palestine_leak alert per leak (unique on leak_id+alert_type); a later full pass UPDATES the deep-analysis row with evidence instead of adding a second alert.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 20 — التحليل الكامل (full) على التسريبات المكشوفة
شغّل `leak_analyzer.py` (مسار `pass_type=full`) على كل تسريب `revealed`، بالنص الكامل + نتائج الصور.
**تحقق:** كل تسريب `revealed` له سجل إضافي بـ `pass_type=full`، ومراجعة يدوية لعيّنة تؤكد منطقية النتائج.

> [v2] التحليل الكامل على `revealed` فقط. استدعاء LLM واحد لكل تسريب؛ حقل `evidence` إلزامي؛ إعادة فحص إشارة إسرائيل. نتائج الصور تُضاف بعد القسم (ب).

### الخطوة 22 — مسار التحليل الفلسطيني المعمّق
اكتب `core/palestine_pipeline.py`: يُفعَّل تلقائياً لأي `geo_classification = palestine` فقط (من preliminary أو full) — بدون أي شرط يدوي أو انتظار.
**تحقق:** لتسريب فلسطيني معروف بالعيّنة، سجل كامل بـ `palestine_deep_analysis` + سجل بـ `alerts`. لتسريب `israel_only` بنفس العيّنة، تأكد أنه انتهى بهدوء بدون أي تنبيه أو معالجة إضافية.

> [v2 قرار 16] استثناء لـ`israel_only`: يدخل `queued` ويُردّ عليه لكشف المخفي؛ بعد التحليل الكامل إن بلغت ثقة فلسطين 0.70 أو أكثر يُعاد تصنيفه `palestine` ويُشغَّل المسار المعمّق مع تنبيه، وإلا ينتهي بهدوء كما بالتحقق أعلاه.

## Criteria

| P9.3 | AUTO | Discord is not used for leak/analysis output (operational emergencies only) | ARCH s3 / s7 (Discord = ops only) |  |
| P9.4 | AUTO | analysis writes leak_analysis/leaks only (INSERT/UPDATE there is fine; raw_leaks is never touched) | DECISIONS (3-tier DB) |  |
| P9.M1 | MANUAL | Preliminary pass on ALL leaks (no pre-filtering) and full pass on revealed leaks, through the proxy with the chain and model_health fallback/circuit breaker | ARCH s3 |  |
| P9.M2 | MANUAL | Palestine pipeline behaviour on real samples (companies/countries extraction quality) | ARCH s3 (company/country extraction) |  |
| P9.M3 | MANUAL | Owner confirms phase 9 | ARCH s2 |  |
| N10.M1 | MANUAL | israel_only leak after the FULL pass: Palestine confidence >= 0.70 -> reclassified palestine + Palestine pipeline + alert; otherwise stays israel_only silently (decision 16, tested on mock) | OWNER_DECISIONS #16 |  |

