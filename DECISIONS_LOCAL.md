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
