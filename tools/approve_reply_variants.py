"""OWNER tool: approve the four reply wordings (writes approved_by_owner + the hash of the exact words).

  .venv/bin/python tools/approve_reply_variants.py          # show the wordings and the current state
  .venv/bin/python tools/approve_reply_variants.py --yes    # approve exactly these wordings
  .venv/bin/python tools/approve_reply_variants.py --revoke # take the approval back
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, reply_variants  # noqa: E402


def main(argv):
    variants, _ = reply_variants.load()
    print("Reply wordings (decision 7):")
    for v in variants:
        print("  -", v)
    path = config.REPLY_VARIANTS_FILE
    text = path.read_text(encoding="utf-8")
    if "--yes" in argv:
        text = re.sub(r"approved_by_owner:.*", "approved_by_owner: true", text)
        text = re.sub(r"approved_sha256:.*", f'approved_sha256: "{reply_variants.wordings_hash(variants)}"', text)
        path.write_text(text, encoding="utf-8")
        print("APPROVED (a real reply is still refused until the pilot gate is open)")
    elif "--revoke" in argv:
        text = re.sub(r"approved_by_owner:.*", "approved_by_owner: false", text)
        text = re.sub(r"approved_sha256:.*", 'approved_sha256: ""', text)
        path.write_text(text, encoding="utf-8")
        print("approval revoked")
    print("approved:", reply_variants.is_approved())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
