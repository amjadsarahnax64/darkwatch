# Phase 13 -- Agents integration (steps 26-29; original steps 18-19 = step 26)

Goal: ImageAgent and LinkAgent only as tools/worker.py subprocesses; consumer rules; alerts; end-to-end mock run.
Basis: ARCH s10, s11; v2 part B.

Exit criteria: `bash ../scripts/phase_section.sh 13` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 13`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
READ FIRST: AGENTS_USAGE.md (calling rules + Agent change protocol). Image download (core/image_fetch.py): for each URL in leaks.images_json download the image through the guarded fetch layer + rate limiter (image/* only, max 8 MB; loopback/mock normally, real site only inside the pilot), save under data/images/, then call insert_discovered_image(conn, str(leak_id), found_in, ABSOLUTE_path) = a NEW leak_images row (never UPDATE). Agent alerts (proposed for Q-ALERT): agent_worker_exit (worker exit 1/3, critical), agent_write_errors (critical), agent_parked_rows (normal). open_pilot_gate.py runs the whole `--upto 13` acceptance (several minutes): use a long timeout. Also: (a) the full pass waits for / includes image+link worker results; (b) dashboard gets the manual-review queue (needs_manual_review=1) and unknown/degraded labels; (c) write tools/open_pilot_gate.py (checks phase tags 1-12, `run_acceptance --upto 13` without FAIL, no BLOCKED.flag, site_lock; then writes data/PILOT_GATE_OPEN.flag, sets DARKWATCH_EXTERNAL_VISION=1 for the pilot, turns the reply switch ON) and tools/run_pilot.py: constant PILOT_MAX_LEAKS = 3, newest leaks from list page 1 only, under site_lock acquire claude; at the end write data/PILOT_DONE.flag, delete PILOT_GATE_OPEN.flag, switch replies OFF, release the lock; fetch_page refuses non-loopback hosts while PILOT_DONE.flag exists (only the owner deletes it) (N13.1). Agents' python: install agents/*/requirements.txt (minus heavy paddle* if absent from the need) into your .venv, run workers as .venv/bin/python tools/worker.py with cwd=agents/<agent>; optional override DARKWATCH_AGENT_PYTHON.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 18 — تحليل صورة واحدة (اختبار)
اكتب `core/vision_analyzer.py`، جرّبه على صورة واحدة معروفة المحتوى.
**تحقق:** الوصف الراجع يطابق فعلياً محتوى الصورة (مراجعة بشرية).

> [v2] **تُنفَّذ بالقسم (ب) بعد الخطوة 25** (ربط ImageAgent الجاهز). لا تكتب `vision_analyzer` تحليلاً من الصفر.

### الخطوة 19 — تحليل الصور على كل التسريبات
شغّله على كل صور التسريبات الموجودة (ظاهرة أو مكشوفة).
**تحقق:** كل تسريب فيه صور له سجل مطابق بجدول `leak_images`.

> [v2] **تُنفَّذ بالقسم (ب)**: `agent_runner.py` يشغّل worker الـImageAgent كعملية مستقلة على صفوف `leak_images`.

### Step 26 (v2 part B)
ImageAgent: `agent_runner.py` يشغّل `agents/image_agent/tools/worker.py --db DB --once` كعملية فرعية (لا استيراد)، يقرأ آخر سطر JSON، يعالج exit codes 0/1/2/3، يوقف بـSIGTERM. *(= خطوتا الأصل 18-19)* **تحقق:** صورة صغيرة ⇒ `generic/skipped_tiny`؛ تشغيل على صور اصطناعية يملأ `leak_images`.

### Step 27 (v2 part B)
LinkAgent: نفس الأسلوب على `leak_links`. **تحقق:** رابط داخلي (169.254.169.254) ⇒ مرفوض بالحجر؛ رابط onion ⇒ `unknown` + مراجعة يدوية؛ لا `benign` بدون Tier2 كامل ومزوّدين اثنين.

### Step 28 (v2 part B)
قواعد المستهلك: `generic+degraded/retryable` ليست نهائية؛ الأرقام المعلَّمة `flagged_numbers` غير مؤكدة؛ `unknown` ليس آمناً. تنبيهات تشغيلية عند exit 1/3 و`write_errors`.

### Step 29 (v2 part B)
تشغيل نهاية-لنهاية على الـmock: سحب ⇒ تخزين ⇒ تحليل أولي ⇒ رد ⇒ إيجنتان ⇒ تحليل كامل ⇒ تنبيه ⇒ لوحة.

## Criteria

| P11.1 | AUTO | both agents are run only as `tools/worker.py` subprocesses (agent dirs from DARKWATCH_AGENTS_DIR or config; not copied) | ARCH s10, s11.1 |  |
| P11.2 | AUTO | worker CLI used correctly: --db plus --once/--loop; --requeue-retryable maintenance referenced | ARCH s10 (worker flags) |  |
| P11.3 | AUTO | worker result handling: exit codes (0/1/2/3) and the last-line JSON summary are parsed | ARCH s10 (stdout JSON lines, last = summary; exit codes) |  |
| P11.4 | AUTO | scraper side enqueues through insert_discovered_* (loaded by path with unique names) or its own idempotent INSERT; never imports agents | ARCH s11.2 |  |
| P11.5 | AUTO | graceful stop: SIGTERM (not SIGKILL) sent to workers | ARCH s10 (SIGTERM finishes the current item) |  |
| P11.6 | HOOK | offline smoke through the build's own worker launcher: tiny image -> generic/skipped_tiny; onion link -> unknown + manual review; 169.254.169.254 -> quarantine_rejected | ARCH s11 + agents' offline paths |  |
| P11.M1 | MANUAL | Alert rules: worker exit 1/3, write_errors, parked rows and manual-review queue are surfaced to the owner (what counts as an operational alert is NOT defined by the spec) | ARCH s11 / OPEN_QUESTIONS Q-ALERT |  |
| P11.M2 | MANUAL | Consumer rules honoured: generic+degraded/retryable is not final; flagged_numbers unverified; unknown is NOT safe; benign needs complete Tier2 + 2 providers + unredacted URL; needs_manual_review goes to a human queue | ARCH s11.5 |  |
| P11.M3 | MANUAL | End-to-end run on a few real leaks under owner supervision (Tier2 against real APIs has never been tested) | START_HERE s2 (unverified) |  |
| P11.M4 | MANUAL | Integration phase confirmed (whole-project sign-off moves to phase 14) | ARCH s2 |  |
| N13.M1 | MANUAL | PILOT per PILOT_GATE.md (automatically as soon as the PILOT_GATE.md conditions are met; no signature): 2-3 real leaks, stored, analysed, replied to if queued (replies run continuously, paced), shown on dashboard, then a COMPLETE STOP and report to the owner | OWNER_DECISIONS #13 + PILOT_GATE.md |  |
| N13.1 | AUTO | pilot runner caps itself: PILOT_MAX_LEAKS (<= 3) exists and PILOT_DONE.flag is written after the pilot | OWNER_DECISIONS #13, #16, #17 |  |

