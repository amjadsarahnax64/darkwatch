# Phase 11 -- Dashboard (steps 21, 23)

Goal: Read-only Flask dashboard over the urgent view, BLOCKED banner, Palestine alerts, system alerts, ambiguous list; port from env (default 8090).
Basis: steps 21, 23.

Exit criteria: `bash ../scripts/phase_section.sh 11` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 11`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Dashboard: israel_only leaks in their own section with NO banner/alert (decision 6); Palestine alerts, system alerts and the ambiguous list are separate sections; red BLOCKED banner when data/BLOCKED.flag exists; leak_links are NEVER rendered as clickable <a href> (quarantined); read-only DB; escape all leak text (XSS). Test with a real server on DASHBOARD_PORT (8090) and real HTTP requests.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 21 — لوحة تحكم أساسية
اكتب `dashboard/`: عرض جدول `leaks` بفلترة وبحث، وبانر أحمر ثابت إذا `data/BLOCKED.flag` موجود.
**تحقق:** فتح `http://127.0.0.1:<port>` يعرض كل البيانات فعلياً، والبانر يظهر فعلياً لما تنشئ `BLOCKED.flag` يدوياً للاختبار (ثم احذفه).

> [v2] المنفذ من `DASHBOARD_PORT`؛ قراءة فقط على DB؛ تحقق بسيرفر حقيقي وطلب HTTP حقيقي (ليس `test_client`). التسريبات والتنبيهات هنا؛ Discord للطوارئ التشغيلية فقط.

### الخطوة 23 — عرض التنبيهات والسجل الغامض على اللوحة
أضف قسم "تنبيهات فلسطين" + قسم تنبيهات النظام + قسم اختياري ثانوي "حالات غامضة (للمراجعة عند التفرّغ)" يعرض `geo_ambiguous_log` — بدون أي مؤشر إلحاح أو تنبيه بصري بارز، فقط قائمة عادية.
**تحقق:** الأقسام الثلاثة تظهر منفصلة وصحيحة، وقسم "الحالات الغامضة" لا يعرقل أو يوقف عرض أو معالجة أي شيء آخر باللوحة.

## Criteria

| P10.1 | AUTO | dashboard code exists and reads the urgent VIEW | ARCH s3 (urgent view feeds dashboard) | F7 |
| P10.2 | AUTO | dashboard is read-only on the DB (no INSERT/UPDATE/DELETE SQL) | WORKSPACE CONVENTION (viewer only; ARCH s3 shows it as a sink) |  |
| P10.3 | AUTO | dashboard port is configurable via env (parallel builds need distinct ports) and is not 8080/8081 | WORKSPACE CONVENTION (per-build ports); START_HERE rule 5 |  |
| P10.M1 | MANUAL | Dashboard tested with a REAL server (not a framework test client): page loads, urgent list correct, geo_ambiguous not shown as urgent | START_HERE rule 11 |  |
| P10.M2 | MANUAL | Remote access is NOT built (deferred until 90% of the project) | ARCH s7 item 2 |  |
| P10.M3 | MANUAL | Owner confirms phase 10 | ARCH s2 |  |
| N11.M1 | MANUAL | Dashboard shows israel_only leaks in a SEPARATE section with no alert or banner (owner decision 6); Palestine alerts appear separately | OWNER_DECISIONS #6 |  |

