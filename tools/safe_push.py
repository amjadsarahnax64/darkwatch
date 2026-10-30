"""D-114: push to origin main ONLY after the secret / data checks pass. Any failed check aborts the push.

  .venv/bin/python tools/safe_push.py            # checks only (what would be pushed, and every problem found); nothing is pushed
  .venv/bin/python tools/safe_push.py --push     # checks, then `git push origin main` through the stored credentials (output is masked; no token is printed or stored)

Checks (on the commits origin/<branch>..HEAD, and on the tracked tree):
  1. the working tree is clean and the branch is ahead only (no divergence);
  2. no path of those commits is a secret or runtime data: .env, data/ (anything), .gate_key, samples/, block_evidence/, dev_pages/, *.db, session / storage-state files, flags, ledgers, backups, key files;
  3. (every commit, not just the net diff) no ADDED line carries a Discord webhook URL, a GitHub / provider token, an authorization header or a private key block;
  4. nothing outside the intended tree: no path above the repository root, no new top-level name unless it is allowed with --allow-new-toplevel NAME;
  5. the tracked tree of HEAD holds no data/ file other than the long-tracked PILOT_DONE.flag.
The history that is ALREADY on origin is not rewritten here (owner decision; see D-102 for data/.gate_key)."""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_PATH = re.compile(
    r"(^|/)\.env($|\.)|(^|/)data/|(^|/)\.gate_key$|(^|/)samples/|(^|/)block_evidence/|(^|/)dev_pages/|\.(db|db-wal|db-shm|sqlite|pem|key|p12|pfx)$|(^|/)\.?storage_state|"
    r"session[^/]*\.json$|\.flag$|\.jsonl$|(^|/)playwright-profile/|(^|/)backups/|(^|/)id_(rsa|ed25519)|\.(zip|tar|gz)$", re.I)
ALLOWED_TRACKED_DATA = {"data/PILOT_DONE.flag", "data/.gitkeep"}
SECRET_PATTERNS = [
    ("discord webhook", re.compile(r"discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")),
    ("github token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")),
    ("provider key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("authorization header", re.compile(r"[Aa]uthorization\s*[:=]\s*['\"]?(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{12,}")),
    ("url with credentials", re.compile(r"https?://[^/\s:@]+:[^/\s@]{3,}@")),
]
# D-116: the checker's own test file holds FAKE secrets on purpose (fixtures for the patterns above; already in local history, which is never rewritten). Only secret-pattern hits in
# exactly this file are ignored; its PATH rules still apply, and every other file is scanned.
FIXTURE_FILES = {"tests/test_safe_push.py"}
MASK = re.compile(r"(https?://)[^/\s@]*@|gh[pousr]_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+|(?i:bearer)\s+\S+")


def git(*args, check=False):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed")
    return r


def mask(text):
    return MASK.sub(lambda m: (m.group(1) + "***@") if m.group(1) else "***", text or "")


def commit_paths(base):
    """Every path ADDED / COPIED / MODIFIED / RENAMED / type-changed in ANY commit of base..HEAD (not only the net diff: a secret added in one commit and removed in the next is still in the pushed
    history). -z and quotepath off: no quoted / escaped names (audit M1)."""
    out = git("-c", "core.quotepath=off", "log", "--name-only", "--diff-filter=ACMRT", "--format=", "-z", f"{base}..HEAD").stdout
    return sorted({n for n in out.replace("\n", "\0").split("\0") if n})


def secret_hits(base):
    """[(file, pattern name)] over the ADDED lines of every commit of base..HEAD. Only the file and the pattern NAME are reported, never the line (audit M2)."""
    out = git("-c", "core.quotepath=off", "log", "-p", "-U0", "--no-color", "--format=", f"{base}..HEAD").stdout
    hits, current = [], "?"
    for line in out.splitlines():
        if line.startswith("+++ "):
            current = line[4:].removeprefix("b/")
        elif line.startswith("+"):
            for name, rx in SECRET_PATTERNS:
                if rx.search(line) and (current, name) not in hits:
                    hits.append((current, name))
    return hits


def check(branch="main", remote="origin", allow_new_toplevel=()):
    """Returns the list of problems (empty = the push may go)."""
    problems = []
    current = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if current != branch:
        problems.append(f"the current branch is {current!r}, not {branch!r}: the checked commits would not be the pushed ones")
    if git("status", "--porcelain").stdout.strip():
        problems.append("working tree is not clean: commit or stash first")
    base = f"{remote}/{branch}"
    if git("rev-parse", "--verify", "-q", base).returncode != 0:
        problems.append(f"{base} is unknown (git fetch first)")
        return problems
    ahead_behind = git("rev-list", "--left-right", "--count", f"{base}...HEAD").stdout.split()
    if len(ahead_behind) != 2:
        problems.append("cannot compare with the remote")
        return problems
    behind, ahead = int(ahead_behind[0]), int(ahead_behind[1])
    if behind:
        problems.append(f"the branch is {behind} commit(s) behind {base}: no push (no force, no rewrite)")
    if not ahead:
        problems.append("nothing to push")
    toplevel_known = {p.split("/")[0] for p in git("ls-tree", "-r", "--name-only", base).stdout.splitlines()}
    for name in commit_paths(base):
        if FORBIDDEN_PATH.search(name) and name not in ALLOWED_TRACKED_DATA:
            problems.append(f"forbidden path in the commits: {name}")
        if name.startswith("/") or ".." in Path(name).parts:
            problems.append(f"path outside the tree: {name}")
        top = name.split("/")[0]
        if top not in toplevel_known and top not in allow_new_toplevel and "/" in name:
            problems.append(f"new top-level directory not allowed: {top}/ (use --allow-new-toplevel {top} if it is intended)")
    for file, pattern in secret_hits(base):
        if file in FIXTURE_FILES:
            continue
        problems.append(f"secret-looking ADDED line ({pattern}) in {file} (the line is not shown)")
    for tracked in git("-c", "core.quotepath=off", "ls-files", "data/").stdout.splitlines():
        if tracked not in ALLOWED_TRACKED_DATA:
            problems.append(f"tracked data file: {tracked}")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--allow-new-toplevel", action="append", default=[])
    args = ap.parse_args(argv)
    git("fetch", "origin", args.branch)
    problems = check(args.branch, allow_new_toplevel=tuple(args.allow_new_toplevel))
    ahead = git("log", "--oneline", f"origin/{args.branch}..HEAD").stdout.strip()
    print("commits to push:\n" + (ahead or "(none)"))
    if problems:
        print("PUSH ABORTED:")
        for p in problems:
            print(" -", p)
        return 1
    print("all checks passed")
    if not args.push:
        return 0
    r = git("push", "origin", f"HEAD:refs/heads/{args.branch}")
    print(mask(r.stdout + r.stderr).strip())
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
