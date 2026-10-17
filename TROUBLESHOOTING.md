# TROUBLESHOOTING -- what to do when something goes wrong (read when stuck; do NOT stop the whole project for ordinary problems)
Principle: an ordinary problem is solved by you, with evidence, inside the rules. You stop and tell the owner ONLY for the "real stops" at the bottom.

## Ordinary problems -> solve and continue
| Situation | What to do |
|---|---|
| A test or acceptance check FAILs | Read the exact message; run it alone; fix the cause in YOUR code (never edit ../acceptance or the test to pass); re-run. Max 3 honest attempts on the same failure with a different hypothesis each time, logged in NOTES.md. Still failing: write OPEN_QUESTIONS_LOCAL.md, continue with other items of the phase, ask at the phase end. |
| Acceptance hook missing / NotImplementedError | Implement the hook in acceptance_hooks.py calling REAL production code (template header lists them per phase). |
| A library / system package is missing | pip into .venv; `playwright install chromium`; apt only via `sudo -n apt-get install -y <named>`; if sudo needs a password this is the single phase-1 stop: ONE exact command listing ALL missing packages for the owner. |
| Python is not 3.11.9 in the shell | use /home/Tesla/.pyenv/versions/3.11.9/bin/python explicitly; call tools as .venv/bin/... |
| Spec silent or two files disagree | Precedence: OWNER_DECISIONS > spec/project_docs > spec/extra/LATER_OVERRIDES.md > rest. Still unclear: pick the safest reading (fail toward caution), write DECISIONS_LOCAL.md BEFORE acting, list it in the phase report. Never guess silently. |
| An agent (Image/Link) does not fit | AGENTS_USAGE.md "Agent change protocol": fix on your side, else AGENT CHANGE REQUEST + .patch in agent_patches/ and continue elsewhere. |
| LLM proxy 8080/8081 not answering | Never start/restart/bind them. Retry with backoff; the 4-model chain falls back; LLMUnavailableError only after the chain is exhausted. Build and test with a fake LLM client; real-call items stay for when the proxy is up (note it in REPORT). |
| Rate limit / usage limit of the Claude subscription | Save state first (PROGRESS, RESUME, commit). The session may end; the next session restarts from RESUME.md. |
| Context is getting long / you feel lost / repeated yourself | PROGRESS entry + RESUME.md + commit now; then redo Session start. If still unsure: `/compact` or ask the owner to start a fresh session. |
| Git problem | Never reset --hard / rebase / amend / force-push. Make a new commit that fixes it. |
| A file you must not edit blocks you (spec, agents, acceptance, CLAUDE.md, settings, PILOT_GATE) | Do not work around it. Record in OPEN_QUESTIONS_LOCAL.md what change is needed and why; continue elsewhere. |
| Mock behaves differently from the real HTML samples | The real samples win: fix the mock and the parser, never the sample. |
| Dashboard port busy | Use DASHBOARD_PORT from env (8090); never 8080/8081; find and stop only your own process. |
| Discord webhook not set | Skip real sending, log to console + data/alerts.log; real-send item stays MANUAL. |
| `site_lock.sh acquire claude` refused because `claude` already holds it from a dead session | `bash ../scripts/site_lock.sh release claude`, then acquire again. A lock held by someone else: wait / continue elsewhere. |
| data/BLOCKED.flag exists from a MOCK or test run | Tests must use a temp data_dir. A flag whose content says `source=mock` may be deleted by you; a flag from the real site is a REAL STOP. |
| acceptance FAIL looks like a CHECKER defect (e.g. a global check flags a fixture) | Collect evidence (command, output, why it is wrong), put it in OPEN_QUESTIONS_LOCAL.md and REPORT.md, do all other work, and report it at the phase end so the owner can tag/override. Never edit ../acceptance. |
| login_manual.py cannot open a visible browser (no DISPLAY / WSLg missing) | Do not fake it. Automatic login is the main path; if it needs the manual fallback and no display exists, tell the owner the one step (WSL2 on Windows 11 has WSLg; otherwise run the script from a desktop session) and continue other work. |
| Disk full / long command hangs | Clean .venv caches, pytest caches, old logs of your own; add timeouts to commands. |

## REAL STOPS (stop everything, alert, tell the owner in Arabic)
1. Any block, CAPTCHA, repeated 403/429 on the real site: BLOCKED.flag + Discord emergency; no bypass, no retries beyond the caps.
2. You are about to touch a secret (.env value, password, session file) or need it printed.
3. A rule in CLAUDE.md "Hard rules" or an OWNER_DECISIONS item would be broken to proceed.
4. Acceptance FAIL you cannot explain after 3 attempts AND it blocks every remaining item of the phase.
5. After the 2-3 pilot leaks: COMPLETE STOP of all real-site activity (replies, backfill, live) until the owner decides.
6. Phase finished: STOP and wait for the owner's confirmation (the only routine stop).

## After solving a problem
Write one line in NOTES.md of the phase (what, why, fix) so the next session does not rediscover it.
