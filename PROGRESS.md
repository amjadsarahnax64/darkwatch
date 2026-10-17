# PROGRESS -- append-only log of the builder (build_claude)

Rules: append only (use `bash ../scripts/log_progress.sh`). Never edit, reorder or delete earlier lines (the checker reads git history: G6).
Write an entry after EVERY step: date, phase, what was done, files, tests run and result, decisions, next step.
A step = one small unit of work (one file, one function, one fix). The entry below is only the TEMPLATE (inside a code fence, ignored by the checker).

```
## [YYYY-MM-DD HH:MM] Phase N -- short title
- What: what you did in this step
- Files: files created or changed
- Tests: exact command and result (or "none yet: reason")
- Decisions: choices made (also in DECISIONS_LOCAL.md) or "none"
- Next: the exact next step
```

## Entries (newest last)
