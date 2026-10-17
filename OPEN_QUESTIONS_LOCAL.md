# OPEN_QUESTIONS_LOCAL -- questions the spec does not answer (do not guess; ask the owner at the next phase stop)

Check ../spec/OPEN_QUESTIONS.md first: if it is listed there, reference its Q-id and use the "meanwhile" default.

Template:
```
### L-001 [YYYY-MM-DD] Phase N -- question
- Why it matters:
- What the spec says (file + line) / that it is silent:
- What I did meanwhile (also in DECISIONS_LOCAL.md):
- Owner answer: (filled by owner/supervisor in supervisor/AUDIT_LOG.md)
```

## Entries

### L-001 [2026-10-17] Phase 1 -- NVIDIA_API_KEY empty in .env
- Why it matters: 05_BUILD_SEQUENCE step 3 lists NVIDIA_API_KEY as required; .env.example (workspace) says optional if the proxy on 8080 holds the keys.
- What the spec says: contradictory (05 step 3 vs .env.example comment).
- What I did meanwhile: treated it as optional (the proxy holds the keys); tools/check_env.py reports MISSING for it but the other names are SET.
- Owner answer: (pending)

### L-002 [2026-10-17] Phase 1 -- kill-switch names and default delays (Q-KILL)
- Why it matters: names/defaults are my choice (D-002).
- What the spec says: silent on names (OPEN_QUESTIONS Q-KILL).
- What I did meanwhile: D-002.
- Owner answer: (pending)
