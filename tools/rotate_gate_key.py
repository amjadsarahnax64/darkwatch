"""Rotate the HMAC key of the signed gates (data/.gate_key). Run by the OWNER (the builder never reads either key).

  .venv/bin/python tools/rotate_gate_key.py                                   # dry run: shows what would happen, changes nothing
  .venv/bin/python tools/rotate_gate_key.py --apply --archive-dir ~/darkwatch_burned_keys
  .venv/bin/python tools/rotate_gate_key.py --verify --old-key ~/darkwatch_burned_keys/<the archived file>

--apply refuses while ANY signed flag is open (pilot gate, session gate, reply switch): close them first. The old key is MOVED (not copied) to the archive directory, which must be outside the
repository and outside data/ (mode 0700, file 0600); the new key is created by the same code that creates it on the first signed write (32 random bytes from `secrets`, O_EXCL, mode 0600). Nothing
prints a key; fingerprints are the first 12 hex digits of sha256(key), which cannot be turned back into the key. --verify proves, in a temporary directory, that a flag signed with the OLD key is
rejected by the NEW one and that the new key signs and validates; PILOT_DONE.flag / SESSION_DONE.flag are plain files and are not affected by a rotation."""
import argparse
import hashlib
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config, site_guard  # noqa: E402

SIGNED_FLAGS = (site_guard.GATE_FLAG, site_guard.REPLY_ON_FLAG, site_guard.SESSION_GATE_FLAG)


def fingerprint(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


def key_problems(path):
    """Why a key file is not usable by the guards (empty list = fine)."""
    out = []
    try:
        st = os.lstat(path)
    except OSError:
        return ["missing"]
    if not stat.S_ISREG(st.st_mode):
        out.append("not a regular file")
    if st.st_uid != os.getuid():
        out.append("not owned by this user")
    if st.st_mode & 0o077:
        out.append(f"mode {oct(st.st_mode & 0o777)} (must be 0600)")
    try:
        if len(Path(path).read_bytes()) != 32:
            out.append("length is not 32 bytes")
    except OSError:
        out.append("unreadable")
    return out


def open_flags(data_dir):
    return [n for n in SIGNED_FLAGS if (Path(data_dir) / n).exists()]


def archive_problems(archive_dir, data_dir):
    archive = Path(archive_dir).expanduser().resolve()
    out = []
    for root, label in ((config.ROOT.resolve(), "the repository"), (Path(data_dir).resolve(), "the data directory")):
        if archive == root or root in archive.parents:
            out.append(f"the archive directory is inside {label} ({root})")
        if archive in root.parents:
            out.append(f"the archive directory CONTAINS {label} ({root}): choose a separate directory")
    return out


def tracked_by_git(path):
    """True when `path` is tracked by the git repository that contains it (False outside a repository or if git is missing)."""
    import subprocess
    try:
        probe = subprocess.run(["git", "-C", str(Path(path).parent), "ls-files", "--error-unmatch", str(Path(path).name)], capture_output=True, text=True, timeout=20)
        return probe.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def rotate(data_dir, archive_dir, apply):
    """Returns (ok, lines). With apply=False nothing is changed."""
    data_dir = Path(data_dir)
    key = data_dir / site_guard.KEY_NAME
    lines, ok = [], True
    flags = open_flags(data_dir)
    if flags:
        lines.append(f"REFUSED: signed flags are open ({', '.join(flags)}): close them first (open_pilot_gate.py --close / --session --close)")
        ok = False
    if (data_dir / site_guard.KEY_NAME).exists() and tracked_by_git(data_dir / site_guard.KEY_NAME):
        lines.append("REFUSED: data/.gate_key is still TRACKED by git: run  git rm --cached data/.gate_key data/monitor.lock  and commit BEFORE rotating, or the new key would show up as a modified tracked file")
        ok = False
    problems = archive_problems(archive_dir, data_dir) if archive_dir else ["--archive-dir is required with --apply (a directory OUTSIDE the repository)"]
    if problems and (apply or archive_dir):
        lines += [f"REFUSED: {p}" for p in problems]
        ok = False
    if key.exists():
        bad = key_problems(key)
        lines.append(f"current key: present, fingerprint {fingerprint(key)}" + (f"  (problems: {', '.join(bad)})" if bad else ""))
    else:
        lines.append("current key: none (a new one is created at the next signed write)")
    if not apply:
        lines.append("DRY RUN: nothing was changed. " + ("It would be moved to the archive and replaced." if ok else "Fix the refusals above first."))
        return ok, lines
    if not ok:
        return False, lines
    archive = Path(archive_dir).expanduser().resolve()
    created = not archive.exists()
    archive.mkdir(parents=True, exist_ok=True)
    if created:
        os.chmod(archive, 0o700)           # an existing directory keeps its mode (never chmod a directory the owner already had)
    old_fp = None
    if key.exists():
        old_fp = fingerprint(key)
        target = archive / f"gate_key.burned-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{os.getpid()}"
        shutil.move(str(key), str(target))
        os.chmod(target, 0o600)
        lines.append(f"old key moved to {target} (mode 0600)")
    new = site_guard._key(data_dir, create=True)      # the same creation code as the first signed write: secrets.token_bytes(32), O_EXCL, 0600
    bad = key_problems(key)
    if new is None or bad:
        lines.append(f"FAIL: the new key is not usable: {', '.join(bad) or 'unreadable'}")
        return False, lines
    lines.append(f"new key created: {key} (mode 0600, 32 bytes), fingerprint {fingerprint(key)}" + (f" (old {old_fp})" if old_fp else ""))
    if old_fp and old_fp == fingerprint(key):
        lines.append("FAIL: the new key equals the old one")
        return False, lines
    return True, lines


def verify(data_dir, old_key):
    """Returns (ok, lines): an OLD-key flag is rejected by the NEW key; the new key signs and validates; the current key file is sane."""
    data_dir, lines, ok = Path(data_dir), [], True

    def check(cond, text):
        nonlocal ok
        lines.append(("PASS " if cond else "FAIL ") + text)
        ok = ok and bool(cond)
    current = data_dir / site_guard.KEY_NAME
    check(not key_problems(current), f"current key file is a regular, owner-only (0600) 32-byte file ({', '.join(key_problems(current)) or 'ok'})")
    old = Path(old_key).expanduser()
    check(old.is_file() and len(old.read_bytes()) == 32, "the archived old key is readable (32 bytes)")
    if not (old.is_file() and current.is_file()):
        return False, lines
    check(fingerprint(old) != fingerprint(current), f"old and new keys differ (fingerprints {fingerprint(old)} vs {fingerprint(current)})")
    with tempfile.TemporaryDirectory(prefix="dw_rotate_verify_") as tmp:
        tmp = Path(tmp)
        os.chmod(tmp, 0o700)
        shutil.copyfile(old, tmp / site_guard.KEY_NAME)
        os.chmod(tmp / site_guard.KEY_NAME, 0o600)
        site_guard.write_signed_flag(tmp, "VERIFY.flag", {"t": 1})
        check(site_guard.signed_flag_valid(tmp, "VERIFY.flag"), "a flag signed with the OLD key validates under the old key (test setup is sound)")
        shutil.copyfile(current, tmp / site_guard.KEY_NAME)
        os.chmod(tmp / site_guard.KEY_NAME, 0o600)
        check(not site_guard.signed_flag_valid(tmp, "VERIFY.flag"), "that OLD-signed flag is REJECTED under the NEW key")
        site_guard.write_signed_flag(tmp, "VERIFY2.flag", {"t": 2})
        check(site_guard.signed_flag_valid(tmp, "VERIFY2.flag"), "the NEW key signs a flag and validates it")
    check(not open_flags(data_dir), "no signed flag is open in the data directory" + (f" (open: {open_flags(data_dir)})" if open_flags(data_dir) else ""))
    return ok, lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir")
    ap.add_argument("--archive-dir", help="where the OLD key is moved (outside the repository and data/)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--old-key", help="with --verify: the archived old key")
    args = ap.parse_args(argv)
    data_dir = Path(args.data_dir).resolve() if args.data_dir else config.DATA_DIR.resolve()
    if args.verify:
        if not args.old_key:
            print("--verify needs --old-key PATH")
            return 2
        ok, lines = verify(data_dir, args.old_key)
    else:
        ok, lines = rotate(data_dir, args.archive_dir, args.apply)
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
