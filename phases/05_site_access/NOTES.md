# Phase 05 NOTES
- core/site_guard.py, core/fetch.py (fetch_page, BrowserSession), adapters/darkforums/auth.py + selectors.py, scripts/login_manual.py + verify_session.py, tests/mock_forum/server.py, tests/conftest.py.
- Guard evidence (N5.M0): tests/test_fetch_guard.py (redirect GET/POST to external host refused, images never fetched, gate/sample/PILOT_DONE rules, refusal before browser/limiter).
- Login evidence (P5.M1): tests/test_auth.py (cap 3, 2FA/unexpected/wrong credentials stop + alert, CAPTCHA = block, expired session re-login, login_manual on the mock).
- Never touched the real site. Real selectors/paths come in phase 6.
