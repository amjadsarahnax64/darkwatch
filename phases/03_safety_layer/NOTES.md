# Phase 03 NOTES
- core/rate_limiter.py (own file data/rate_limiter.db), core/block_detector.py (detector, handle_block, BlockMonitor, guard_startup), core/discord_notify.py.
- Hooks filled in acceptance_hooks.py; tests in tests/test_safety.py (40 tests total pass).
- Session-expiry handling (re-login cap 3, session_expired alert) belongs to phase 5 (auth); the detector only flags a redirect when logged_in=True.
