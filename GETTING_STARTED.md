# GETTING_STARTED -- practical how-tos for the builder (read once at phase 1; facts, not rules)
Rules are in CLAUDE.md. The plan is `../spec/project_docs/05_BUILD_SEQUENCE.md`. Phases: `../spec/PHASES.md` (14 phases).

## Environment (owner's machine: WSL Ubuntu, user Tesla, pyenv Python 3.11.9)
```bash
cd ~/DarkWebProject/build_claude
# Non-interactive shells may lack pyenv shims: use the explicit interpreter and call venv tools by path (activation does not persist between Bash calls):
#   $HOME/.pyenv/versions/3.11.9/bin/python -m venv .venv ; then .venv/bin/python -m pip ..., .venv/bin/pytest, .venv/bin/python ...
$HOME/.pyenv/versions/3.11.9/bin/python -m venv .venv && .venv/bin/python --version     # must print 3.11.9
.venv/bin/python -m pip install -r requirements.txt && .venv/bin/python -m playwright install chromium
git config user.name  >/dev/null || git config user.name  "darkwatch-builder"   # local to this repo
git config user.email >/dev/null || git config user.email "builder@darkwatch.invalid"
```
Never run heavy local models or `time_engines.sh` (it froze the machine before). 16 GB RAM, CPU only.

## Layout the checker expects (names are WORKSPACE CONVENTION, not owner spec)
* `core/rate_limiter.py` (functions `wait_turn(kind)`; `BEGIN EXCLUSIVE`; table `site_rate_limiter` in `data/rate_limiter.db`) and `core/block_detector.py`.
* exactly ONE `fetch_page()` and Playwright imported only in that module.
* `core/config.py`: kill switches for reply / backfill / live (names containing reply|backfill|live + enable|disable|kill|switch), geo constants 0.70 / 0.30, `DASHBOARD_PORT` default 8090.
* `acceptance_hooks.py` at the build root: copy `../acceptance/acceptance_hooks.template.py` at phase 2 and fill the hooks of each phase when you reach it; every hook calls the real production code with the arguments given (temp dirs, fakes). Never touch the live site, the real proxies, Discord or the real `data/`.
* `tests/mock_forum/` (local HTTP server: login, list pages with N pages, thread pages with hidden part revealed after POST reply, 403/429 and CAPTCHA modes) and `tests/fixtures/` (saved HTML + synthetic images). Real HTML pages are fetched by you at the start of phase 6 (OWNER_DECISIONS #12, see phases/06*/BRIEF.md) and saved to `tests/fixtures/real_html/` and write parsers against them (never guess selectors).
* `.gitignore`: `.env`, `.venv/`, `data/`, `*.db`, `*.sqlite`, `**/storage_state*.json`, `data/*.json`, `__pycache__/`, `*.pyc`.
* `.env.example`: SITE_USERNAME, SITE_PASSWORD, NVIDIA_API_KEY (+ _2.._20), SESSION_STORAGE_PATH, DISCORD_WEBHOOK_URL, DASHBOARD_PORT, DARKWATCH_AGENTS_DIR. Names only.
* Agents: `../agents/image_agent`, `../agents/link_agent` (read-only). Phase 2 needs their `core/db_writer.py` `init_db`/`insert_discovered_*` loaded BY PATH (importlib, unique module names) to prove DB compatibility; no other agent import anywhere.
* Seed content for the watchlist: `../spec/project_docs/seed/watchlist_content_approved.md`.

## Rhythm
Per step: code, run the step's verification for real, `bash ../scripts/log_progress.sh N ...`, update RESUME.md, commit. End of phase: acceptance, auditor subagent (fresh context, reads only), fix, proposer once, then STOP for the owner. Tell the owner in Palestinian Arabic.

## Owner machine facts (fixed)
* pyenv is installed at /home/Tesla/.pyenv; version 3.11.9 exists. Create the venv with the explicit path: `/home/Tesla/.pyenv/versions/3.11.9/bin/python -m venv .venv` (the owner already did the same for image_agent). Then `.venv/bin/python --version` must print 3.11.9.
* The owner puts SITE_USERNAME / SITE_PASSWORD / NVIDIA keys / DISCORD_WEBHOOK_URL in `.env` BEFORE starting. You create `.env.example` (names only) and a script `tools/check_env.py` that prints which NAMES are set (never values). Do not `cat` .env.

## Proxies (the OWNER starts them; you are a client only)
* Text LLM proxy: `LLM_PROXY_URL` (default http://127.0.0.1:8080/v1); `call_llm` posts to `<LLM_PROXY_URL>/chat/completions`, ALWAYS with an explicit `model` (chain order in spec/project_docs/04_LLM_MODELS.md; code sample there). Check reachability with a tiny GET/POST; if down, retry with backoff, then fall back per chain, and keep building with the fake transport (TROUBLESHOOTING).
* Image proxy 8081 is used only by ImageAgent via its env: `DARKWATCH_PRIMARY_BASE_URL` (default http://127.0.0.1:8081/v1) and `DARKWATCH_LLM_BASE_URL` (8080). Pass these env vars to the worker subprocess; never call 8081 yourself.
* The owner may give other URLs in `.env`: always read them from env, never hard-code.

## Extra notes (from the independent review)
* Mock forum port: 127.0.0.1:8765 (never 8080, 8081 or 8090). the mock URL is a constant in config (always 127.0.0.1:8765); the real URL only in `SITE_REAL_BASE_URL`.
* DEPENDENCIES ARE YOURS TO INSTALL AND VERIFY (phase 1, `tools/check_system_deps.py`): pip packages into .venv, `playwright install chromium`, then check tesseract + the browser libraries (libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2/libasound2t64 tesseract-ocr libmagic1). For missing apt packages try ONLY `sudo -n apt-get install -y <those named packages>` (non-interactive). If sudo needs a password, this is the single phase-1 stop: list ALL missing packages in ONE exact command for the owner, then re-run the check after he runs it. Never use sudo for anything else. The check must prove it: launch headless chromium on about:blank, run `tesseract --version`, import every package in requirements.txt.
* Hooks run with the build root as cwd and on `sys.path`: production code must be importable from the build root (e.g. `core/...`). `DARKWATCH_AGENTS_DIR` is exported to hooks.
* From phase 2: at least one offline pytest per phase (check G14).
* `init_db` (phase 2): creates the 13 own tables + raw_leaks + model_health + view, THEN loads both agents' `core/db_writer.py` BY PATH (unique module names; dir from `DARKWATCH_AGENTS_DIR`, default `../agents`) and calls their `init_db` so `leak_images`/`leak_links` exist (doc 03: you do not define those two).
* `.env.example` names (final): SITE_USERNAME, SITE_PASSWORD, NVIDIA_API_KEY (+ _2.._20), SESSION_STORAGE_PATH, DISCORD_WEBHOOK_URL, DASHBOARD_PORT, DARKWATCH_AGENTS_DIR, SITE_REAL_BASE_URL (real URL; the mock URL is a constant, SITE_BASE_URL is ignored), DARKWATCH_EXTERNAL_VISION, DARKWATCH_MODEL_HEALTH_DB. requirements must include rapidfuzz, PyYAML, flask, playwright, requests, python-dotenv, beautifulsoup4, pytest.
* Update the shipped `.gitignore` (it already lists session/raw_html patterns; keep them).
* Watchlist (step 6): `config/watchlist.yaml` from `../spec/project_docs/seed/watchlist_content_approved.md`; `SELECT COUNT(*) FROM watchlist_terms` must equal the yaml item count; normalization lives in `core/normalize.py`.

* Layout the checker expects (additional): `adapters/darkforums/reply.py` (the only scraper-side module that POSTs), `core/backfill.py`, `core/live_monitor.py`, `dashboard/`, `evaluation/`, `tools/` (check_env.py, check_system_deps.py, open_pilot_gate.py, run_pilot.py, capture_samples.py, run_*.sh).
* Order inside a step: `log_progress.sh` BEFORE the first acceptance run of a phase (G5 needs the PROGRESS entry).
* Memory files: PROGRESS only via log_progress.sh; DECISIONS_LOCAL.md / OPEN_QUESTIONS_LOCAL.md may be appended with `cat >> file <<'EOF'`; RESUME/TODO/CHECKLIST/NOTES/REPORT with the Edit/Write tools.
* Playwright: if browsers already exist on the machine (PLAYWRIGHT_BROWSERS_PATH, /opt/pw-browsers), pin the `playwright` version in requirements.txt to the one matching those browsers instead of upgrading; on the owner's fresh machine an unpinned install + `playwright install chromium` is fine.
* Site lock lives outside the build folder: `../.site_lock/info` (holder=claude), created by `bash ../scripts/site_lock.sh acquire claude` (allowed). `tools/capture_samples.py` checks: phases 3 and 5 tagged (`git tag`), lock holder == claude, no BLOCKED.flag.
* The browser guard also aborts image/media/font/tracker sub-requests (leak images and links are never fetched by the browser); canonical guard test file: `tests/test_fetch_guard.py` (evidence for N5.M0).
* Commit RESUME.md BEFORE `tag_phase.sh` (it requires a clean tree).
* `.env` does not exist until the owner creates it: `check_env.py` printing MISSING names is expected in the sandbox/first run; if `.env` is missing on the real machine ask the owner once.
* Hard stop rule has no machine enforcement: after `tag_phase.sh N` you STOP and report in Arabic; never start phase N+1 yourself.
* Table count: 11 own + raw_leaks + model_health + leak_images/leak_links (from the agents' init_db) = 15 (the build has 16 since phase 9: + reply_claims, D-036).
