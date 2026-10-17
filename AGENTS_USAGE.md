# AGENTS_USAGE -- how to use ImageAgent and LinkAgent (read before phase 13; skim at phase 2 for the DB tables)

## Where the facts are (read these, do not guess)
- `../spec/CONTRACTS.md`: C2 worker CLI + exit codes, C3 ImageAgent contract, C4 LinkAgent contract, C5 DB tables/helpers (C5a/C5b schemas, C5c signatures, C5d insert behaviour), C6 consumer rules.
- `../agents/image_agent/README.md` (+ `tools/README_worker.md`) and `../agents/link_agent/README.md` (+ `tools/README_worker.md`).
- `../spec/ARCHITECTURE.md` sections 10-11 (process model).

## How you call them (summary)
1. Each agent = ONE separate OS process: run `python tools/worker.py --db <your darkwatch.db> --once` (or `--loop`) from the agent's own root, with the agent's own interpreter/env if it needs one. Never import agent modules into your process, never use threads for them.
2. You enqueue work by inserting rows into `leak_images` / `leak_links` (use `insert_discovered_*` loaded BY PATH under unique module names, or equivalent idempotent SQL; CONTRACTS C5d).
3. The worker is the only writer of the analysis columns. You only read results.
4. Parse the last stdout line (JSON summary); handle exit codes 0/1/2/3 (CONTRACTS C2); stop workers with SIGTERM.
5. Consumer rules (C6): generic+degraded/retryable is not final; flagged_numbers unverified; unknown is NOT safe; benign only per its definition; needs_manual_review goes to the human queue.
6. Image reading goes through the proxy on 8081 (client only). Synthetic images only until the owner says otherwise (OWNER_DECISIONS #5 covers the pilot).

## If something does not fit or does not work (AGENT CHANGE PROTOCOL)
The agents are finished and tested; `../agents/` is read-only for you and `acceptance` fails if it changes (G8: no copy of agent code in the build either).
1. First assume YOUR integration is wrong. Re-read the contract, re-run the agent's own tests (README "Running the tests") to see if the agent itself works on this machine (tesseract installed? env vars? proxy 8081 reachable?).
2. Fix it on YOUR side: adapter / wrapper in your `agent_runner.py`, schema alignment in your DB, config. Record in DECISIONS_LOCAL.md.
3. Only if the agent itself is proven faulty or incompatible (reproduce with a minimal case, quote the exact error): STOP that step. Write in OPEN_QUESTIONS_LOCAL.md an "AGENT CHANGE REQUEST": what fails, minimal reproduction, which file/line, and the smallest proposed patch saved as `agent_patches/<name>.patch` (in YOUR build, not applied). Tell the owner in Arabic and continue with other work.
4. The OWNER decides: he applies the patch to `agents/` himself (or asks the assistant who prepared the package), then regenerates the manifests. You never edit `../agents/`, never chmod it, never work around the checker.

## Practical notes (from the simulation)
* Install what the agents need into YOUR .venv (never into agents/): `.venv/bin/python -m pip install pillow pytesseract python-magic rapidfuzz requests idna` (and `agents/*/requirements.txt` minus the heavy paddle* if the 16 GB CPU-only machine cannot take them; the agents degrade gracefully). System packages: `tesseract-ocr`, `libmagic1`.
* Always `.venv/bin/python -m pip`, never `.venv/bin/pip` (hard-coded shebang can write into another venv).
* Run workers with an interpreter path that is world-readable (the image sanitizer drops privileges; a 0700 parent directory makes it fail with UnidentifiedImageError). Run the agent's own selftest once if it exists.
* Set `DARKWATCH_MODEL_HEALTH_DB=<your data dir>/agents_model_health.db` and `PYTHONDONTWRITEBYTECODE=1` for worker subprocesses so nothing is written inside agents/.
* Image rows need a LOCAL absolute path: see core/image_fetch.py in the Phase 13 brief.
