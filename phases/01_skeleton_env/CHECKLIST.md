# Phase 01 CHECKLIST (tick only after the check ran for real; builder keeps this file current)

- [ ] P1.1 (AUTO) Python 3.11.x or 3.12 venv exists at .venv (owner 2026-10-08: 3.11.9 via pyenv)
- [ ] P1.2 (AUTO) .env.example lists the needed variables (no real values); .env is gitignored
- [ ] P1.3 (AUTO) data/ directory exists (home of rate_limiter.db and BLOCKED.flag)
- [ ] P1.4 (AUTO) config defines kill switches for auto-reply, backfill and live monitor
- [ ] P1.5 (AUTO) dependency manifest present (requirements*.txt or pyproject.toml)
- [ ] P1.6 (AUTO) project skeleton: .gitignore ignores .env and data/*.db; tests/ directory exists
- [ ] P1.M (MANUAL) Owner confirms phase 1 (mandatory stop; no auto-continue)
