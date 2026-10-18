# imported automatically by every python child process started by a test (PYTHONPATH is set by tests/conftest.py)
try:
    import netguard
    netguard.install()
except Exception:  # never break a child process because of the guard itself
    pass
