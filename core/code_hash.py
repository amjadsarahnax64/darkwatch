"""D-114: a hash of the CODE (tracked files, content ids from git) used to reuse a green acceptance result while nothing that matters has changed.
Everything tracked counts except the evidence folder's data and notes (audit M4); ../acceptance and ../scripts are hashed too."""
import hashlib
import subprocess

from core import config

# audit M4: strict. Only the evidence folder's data and notes are left out; every other tracked file (docs, *.md, *.txt, requirements, patches) counts, because the acceptance run
# reads wording in some of them. A needless re-run costs minutes; a stale green would cost trust. The acceptance checkers and the workspace scripts count too.
NOT_CODE_PREFIXES = ()
EVIDENCE_PREFIX = "evidence/"
EVIDENCE_CODE_SUFFIXES = (".py", ".sh")
ACCEPTANCE_FLAG = "ACCEPTANCE_OK.flag"


def _git(args):
    return subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True, text=True, timeout=60)


def is_clean():
    r = _git(["status", "--porcelain"])
    return r.returncode == 0 and not r.stdout.strip()


def code_hash():
    """sha256 over `mode blob-id path` of every tracked code file; None when git cannot say. The same code gives the same hash whatever the commit message or the notes."""
    r = _git(["ls-files", "-s"])
    if r.returncode != 0:
        return None
    lines = []
    for line in r.stdout.splitlines():
        meta, _, path = line.partition("\t")
        if not path or (path.startswith(EVIDENCE_PREFIX) and not path.endswith(EVIDENCE_CODE_SUFFIXES)):
            continue
        lines.append(f"{meta.split()[0]} {meta.split()[1]} {path}")
    digest = hashlib.sha256("\n".join(sorted(lines)).encode())
    for folder in ("acceptance", "scripts"):                       # the judge and the workspace scripts live next to the build
        base = config.ROOT.parent / folder
        for f in sorted(base.rglob("*")) if base.is_dir() else []:
            if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
                digest.update(f"{folder}/{f.relative_to(base)}".encode())
                digest.update(f.read_bytes())
    return digest.hexdigest()


def acceptance_cached(data_dir):
    """(ok, text): a signed ACCEPTANCE_OK.flag whose code hash equals the current one, on a clean tree."""
    from core import site_guard
    if not site_guard.signed_flag_valid(data_dir, ACCEPTANCE_FLAG):
        return False, "no signed acceptance record"
    try:
        import json
        info = json.loads((site_guard._base(data_dir) / ACCEPTANCE_FLAG).read_text(encoding="utf-8")).get("info") or {}
    except (OSError, ValueError):
        return False, "acceptance record unreadable"
    now = code_hash()
    if not is_clean():
        return False, "working tree is not clean: the cached result cannot be trusted"
    if now is None or info.get("code_hash") != now:
        return False, "code changed since the recorded acceptance run"
    return True, f"acceptance --upto 13 reused (code hash {now[:12]}, recorded {info.get('recorded_at')}, run result {info.get('result')})"


def record_acceptance(data_dir, result_text):
    from core import site_guard
    site_guard.write_signed_flag(data_dir, ACCEPTANCE_FLAG, {"code_hash": code_hash(), "recorded_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()), "result": result_text[:200]})
