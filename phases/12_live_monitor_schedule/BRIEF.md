# Phase 12 -- Live Monitor and scheduling (steps 24-25)

Goal: 30-minute first-page monitor with source_post_id catch-up, scrape_runs, manual start, BLOCKED.flag check.
Basis: steps 24-25; F6.

Exit criteria: `bash ../scripts/phase_section.sh 12` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 12`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Also write RUNBOOK_AR.md in the build root, in Palestinian Arabic, for the owner: exact commands to start/stop backfill, live monitor, dashboard (http://localhost:8090 works from Windows too under WSL2), the agents' workers, how to read alerts / BLOCKED.flag and clear it after the owner checked the site, and where the logs are. Add tools/run_backfill.sh, run_live.sh, run_dashboard.sh. Nothing auto-starts (manual start rule). Live gap catch-up: always scan ALL of page 1 for unknown source_post_id (a bumped old thread or a sticky at the top must not hide new threads below it); walk back to older pages only while a page contains no known id.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 24 — وضع المراقبة المستمرة (Live Monitor)
حوّل الزاحف لوضع دوري: فحص الصفحة الأولى فقط، ويمرّر أي تسريب جديد على نفس المسار الكامل (preliminary → queued? → reveal → full → palestine) فوراً. يتحقق من عدم وجود `BLOCKED.flag` قبل ما يشتغل.
**تحقق:** إضافة/انتظار تسريب جديد فعلي، والتأكد أن النظام يكتشفه ويكمل عليه المسار كامل دون إعادة زحف الأرشيف.

> [v2] على الـmock أولاً. فحص `BLOCKED.flag` قبل التشغيل؛ 30 دقيقة، الصفحة الأولى؛ سدّ الفجوة بـ`source_post_id`.

### الخطوة 25 — جدولة التشغيل الدوري
فعّل تشغيل دوري (cron أو جدولة نظام) لوضع Live Monitor.
**تحقق:** `scrape_runs` يسجّل تشغيلات فعلية متتالية بفواصل صحيحة، دون تدخل يدوي.

> [v2] الجدولة لا تُفعَّل تلقائياً قبل موافقة المالك (بدء Backfill/Live يدوي حالياً).
---

## Criteria

| P7.2 | AUTO | backfill and live monitor are separate entry points; live interval is 30 minutes in config | ARCH s3 (parallel Backfill + Live every 30 min) | F6 |
| P7.4 | AUTO | no auto-start (no cron/systemd/@reboot): starting backfill/live is manual | ARCH s3 / owner decision (manual start) | F6 |
| P7.6 | HOOK | live_gap_catchup: steady state reads only page 1; after a gap it walks back until a known source_post_id | ARCH s3 / owner decision (first page + gap catch-up) | F6 |
| P7.M1 | MANUAL | Backfill and Live run in parallel on the real site without a block, sharing the rate limiter | ARCH s3 (parallel, shared limiter) |  |
| N12.MC | MANUAL | Owner confirms phase 12 (Live Monitor + scheduling; started manually, never auto-start) | ARCH s2 |  |

