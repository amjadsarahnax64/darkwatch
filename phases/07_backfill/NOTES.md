# Phase 07 NOTES
- core/backfill.py, core/checkpoints.py, tools/run_backfill.py (manual start, mock by default). Design and rules: DECISIONS_LOCAL D-028.
- N7.M1 evidence: tests/test_backfill.py::test_tool_kill_and_resume_on_mock (SIGKILL mid-run, restart resumes), test_resume_from_checkpoint_dynamic_page_count (7 and 12 pages), test_page_count_is_read_from_the_page_every_run_and_may_grow.
- No contact with the real site in this phase.
