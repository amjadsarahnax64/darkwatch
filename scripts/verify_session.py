"""Step 8: load the saved session in a headless browser and open a page that needs login.

Prints only the health-check result, never cookies or credentials. Exit 0 = logged in.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums import auth  # noqa: E402

if __name__ == "__main__":
    status = auth.check_session()
    print(("LOGGED IN: " if status.valid else "NOT LOGGED IN: ") + status.message)
    sys.exit(0 if status.valid else 1)
