# Phase 01 -- Skeleton and environment (steps 1-3)

Goal: Folders, venv (Python 3.11.x/3.12), requirements, .env.example, kill switches, mock_forum/fixtures dirs.
Basis: 05_BUILD_SEQUENCE v2 steps 1-3; owner decision 2026-10-08 (Python 3.11.9).

Exit criteria: `bash ../scripts/phase_section.sh 1` | judge: `python3 ../acceptance/run_acceptance.py --build . --phase 1`
Reminder: mock first; no real site before PILOT_GATE.md has its automatic conditions met (no signature) (Owner decisions 12-13); STOP after the phase and wait for the owner.

## Phase notes
Install and VERIFY all dependencies yourself (GETTING_STARTED: tools/check_system_deps.py; sudo -n apt-get install only for the named packages). Read build_claude/GETTING_STARTED.md first (explicit pyenv interpreter, .env.example names, .gitignore, mock port 8765). Update .gitignore/requirements/.env.example per its notes. Never print .env. Playwright may be imported ONLY in the module that defines fetch_page, plus scripts/login_manual.py, tools/capture_samples.py and tools/check_system_deps.py (P5.1); those scripts should call helpers of the fetch module where possible. If the explicit pyenv path is missing use the first python3.11/python3.12 on PATH, log a DECISIONS_LOCAL entry and continue. Never assign a variable named *password/key/secret/token/webhook* to a string literal (G11); hold env-var NAMES in constants without those words.

## Plan steps for this phase (verbatim from spec/project_docs/05_BUILD_SEQUENCE.md)

### الخطوة 1 — هيكل المجلدات
أنشئ كل المجلدات المذكورة بـ `docs/01_ARCHITECTURE.md` (فارغة أو بملف `__init__.py`/`.gitkeep`).
**تحقق:** `find . -type d` يُظهر كل المجلدات المطابقة للخريطة.

> [v2] أضف أيضاً: `core/rate_limiter.py, normalize.py, model_health.py, discord_notify.py, agent_runner.py, config.py`، و`tests/fixtures`, `tests/mock_forum`, `data/` (فيه `.gitkeep`)، و`config/` — حسب `01_ARCHITECTURE.md` v2. مفاتيح الإيقاف (رد آلي / Backfill / Live) تُعرَّف بـ`core/config.py`.

### الخطوة 2 — البيئة الافتراضية والمكتبات
أنشئ virtualenv، ثبّت من `requirements.txt`، ثبّت متصفحات Playwright.
**تحقق:** `python -c "import playwright, flask, requests, dotenv, bs4, yaml; print('ok')"` يطبع `ok`.

> [v2] البيئة: `python3 -m venv .venv` بعد تفعيل Python 3.11.9 عبر pyenv (قرار المالك #3؛ القاعدة: venv معزول على بايثون أقدم من النظام، ولا تلمس بايثون النظام أبداً). بعد `pip install` شغّل `playwright install chromium` (أو الأمر المكافئ الذي يختاره البنّاء). `requirements.txt` النهائي: playwright, flask, requests, python-dotenv, beautifulsoup4, pytest, PyYAML, rapidfuzz (للتلميح الضبابي).

### الخطوة 3 — ملف `.env`
تأكد أن `.env` موجود ومُعبَّى (من قبل المستخدم، ليس منك).
**تحقق:** سكربت يحمّل `.env` ويتأكد أن `SITE_USERNAME`, `SITE_PASSWORD`, `NVIDIA_API_KEY` موجودة وغير فارغة — بدون طباعة قيمها.

> [v2] `.env` يعبّيه المالك فقط. `.env.example` أسماء فقط. أضف `DISCORD_WEBHOOK_URL` و`DASHBOARD_PORT` (ليس 8080/8081) و`DARKWATCH_AGENTS_DIR`. **كلمة سر المنتدى انلصقت بالمحادثة سابقاً: لازم المالك يغيّرها قبل أي استخدام.** ممنوع طباعة أي قيمة سرية.

## Criteria

| P1.1 | AUTO | Python 3.11.x or 3.12 venv exists at .venv (owner 2026-10-08: 3.11.9 via pyenv) | owner decision 2026-10-08 (spec doc says 3.11+) | F4 |
| P1.2 | AUTO | .env.example lists the needed variables (no real values); .env is gitignored | owner decision: credentials only from .env | F5 |
| P1.3 | AUTO | data/ directory exists (home of rate_limiter.db and BLOCKED.flag) | ARCH s3 (rate_limiter.db separate file); DECISIONS (data/BLOCKED.flag) |  |
| P1.4 | AUTO | config defines kill switches for auto-reply, backfill and live monitor | WORKSPACE CONVENTION (names not given by owner; see OPEN_QUESTIONS Q-KILL) | - |
| P1.5 | AUTO | dependency manifest present (requirements*.txt or pyproject.toml) | WORKSPACE CONVENTION (reproducible venv) |  |
| P1.6 | AUTO | project skeleton: .gitignore ignores .env and data/*.db; tests/ directory exists | WORKSPACE CONVENTION |  |
| P1.M | MANUAL | Owner confirms phase 1 (mandatory stop; no auto-continue) | ARCH s2 |  |

