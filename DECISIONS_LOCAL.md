# DECISIONS_LOCAL -- every choice or deviation that is not literally in ../spec/

Add the entry BEFORE acting. Never delete entries; to change a decision add a new entry that supersedes it.
If the spec is silent on something important, also add it to OPEN_QUESTIONS_LOCAL.md and tell the owner. The owner/supervisor answer in supervisor/AUDIT_LOG.md.

Template:
```
### D-001 [YYYY-MM-DD] Phase N -- title
- Choice: what you decided
- Why: reason
- Spec reference: file + section/line, or "spec silent (OPEN_QUESTIONS Q-xxx)"
- Deviation from spec: yes/no (if yes, owner approval needed before the phase can be confirmed)
```

## Entries

### D-001 [2026-10-17] Phase 1 -- reset of stale simulation state
- Choice: overwrote RESUME.md to the true initial state (phase 1, NOT STARTED) and reset phases/02_database_watchlist/REPORT.md to its header line.
- Why: at session start RESUME.md claimed "phase 2 DONE, acceptance PASS" and REPORT.md cited D-003/D-004, but git (one commit), PROGRESS.md (no entries), tags (none) and the tree (no .venv/tools/tests) show no work. Leftovers of a simulation packaged by mistake. Owner informed and instructed the reset in-session.
- Spec reference: CLAUDE.md Law 1 (files are memory); owner instruction 2026-10-17
- Deviation from spec: no

### D-002 [2026-10-17] Phase 1 -- config constants chosen by the builder
- Choice: kill switches are `ENABLE_AUTO_REPLY=False`, `ENABLE_BACKFILL=True`, `ENABLE_LIVE_MONITOR=True` plus flag files `data/KILL_{REPLY,BACKFILL,LIVE}.flag`; delays read 2-5 s, reply 5-15 s (F1). Pilot-time pacing (decision 18) comes in later phases.
- Why: spec gives no names (Q-KILL); constants are not wired yet, wiring and tests come in phases 7-9.
- Spec reference: PHASES.md P1.4 (WORKSPACE CONVENTION), OPEN_QUESTIONS Q-KILL
- Deviation from spec: no

### D-003 [2026-10-17] Phase 1 -- NVIDIA_API_KEY optional in check_env
- Choice: tools/check_env.py requires only SITE_USERNAME and SITE_PASSWORD; NVIDIA_API_KEY is reported as optional (see L-001).
- Why: .env.example says the 8080 proxy may hold the keys.
- Spec reference: 05_BUILD_SEQUENCE step 3 vs .env.example (contradiction), L-001
- Deviation from spec: possible (step 3 lists it); owner answer pending
