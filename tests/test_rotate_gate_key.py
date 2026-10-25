"""D-103: tools/rotate_gate_key.py (the owner rotates data/.gate_key; the builder never reads a key). Temp dirs only."""
import os
import stat

import pytest

from core import config, site_guard
from tools import rotate_gate_key as rk


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    site_guard.write_signed_flag(d, "OLD.flag", {"a": 1})              # creates the first key (0600) and a flag signed with it
    (d / "OLD.flag").rename(d / "OLD.flag")
    return d


def test_dry_run_changes_nothing(data, tmp_path, capsys):
    before = (data / ".gate_key").read_bytes()
    assert rk.main(["--data-dir", str(data), "--archive-dir", str(tmp_path / "arch")]) == 0
    assert (data / ".gate_key").read_bytes() == before and not (tmp_path / "arch").exists()
    assert "DRY RUN" in capsys.readouterr().out


def test_apply_moves_the_old_key_out_creates_a_new_0600_key_and_rejects_old_flags(data, tmp_path, capsys):
    old = (data / ".gate_key").read_bytes()
    assert site_guard.signed_flag_valid(data, "OLD.flag")
    arch = tmp_path / "burned"
    assert rk.main(["--data-dir", str(data), "--archive-dir", str(arch), "--apply"]) == 0
    out = capsys.readouterr().out
    [archived] = list(arch.iterdir())
    assert archived.read_bytes() == old and stat.S_IMODE(archived.stat().st_mode) == 0o600 and stat.S_IMODE(arch.stat().st_mode) == 0o700
    new = (data / ".gate_key").read_bytes()
    assert len(new) == 32 and new != old and stat.S_IMODE((data / ".gate_key").stat().st_mode) == 0o600
    assert not site_guard.signed_flag_valid(data, "OLD.flag")           # the old signed flag is rejected by the new key
    assert old.hex() not in out and new.hex() not in out                # no key is ever printed
    assert rk.main(["--data-dir", str(data), "--verify", "--old-key", str(archived)]) == 0
    assert "PASS" in capsys.readouterr().out


def test_apply_refuses_while_a_signed_flag_is_open(data, tmp_path, capsys):
    site_guard.write_signed_flag(data, site_guard.SESSION_GATE_FLAG, {"session_id": "s1"})
    before = (data / ".gate_key").read_bytes()
    assert rk.main(["--data-dir", str(data), "--archive-dir", str(tmp_path / "arch"), "--apply"]) == 1
    assert (data / ".gate_key").read_bytes() == before and "signed flags are open" in capsys.readouterr().out


@pytest.mark.parametrize("where", ["inside_repo", "inside_data", "none"])
def test_apply_refuses_an_archive_inside_the_repository_or_data_or_missing(data, tmp_path, capsys, where):
    arch = {"inside_repo": str(config.ROOT / "burned_keys"), "inside_data": str(data / "burned"), "none": None}[where]
    argv = ["--data-dir", str(data), "--apply"] + (["--archive-dir", arch] if arch else [])
    before = (data / ".gate_key").read_bytes()
    assert rk.main(argv) == 1
    assert (data / ".gate_key").read_bytes() == before and not (config.ROOT / "burned_keys").exists()
    assert "REFUSED" in capsys.readouterr().out


def test_verify_fails_when_the_key_was_not_actually_changed(data, tmp_path, capsys):
    same = tmp_path / "same_key"
    same.write_bytes((data / ".gate_key").read_bytes())
    os.chmod(same, 0o600)
    assert rk.main(["--data-dir", str(data), "--verify", "--old-key", str(same)]) == 1
    out = capsys.readouterr().out
    assert "FAIL old and new keys differ" in out and "FAIL that OLD-signed flag is REJECTED" in out


def test_verify_flags_a_key_with_a_wide_mode(data, tmp_path, capsys):
    os.chmod(data / ".gate_key", 0o644)
    old = tmp_path / "old"
    old.write_bytes(os.urandom(32))
    assert rk.main(["--data-dir", str(data), "--verify", "--old-key", str(old)]) == 1
    assert "mode 0o644" in capsys.readouterr().out


def _git(cwd, *a):
    import subprocess
    return subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *a], cwd=str(cwd), capture_output=True, text=True)


def test_apply_refuses_while_the_key_is_still_tracked_by_git_and_works_after_untracking(tmp_path, capsys):
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    site_guard.write_signed_flag(repo / "data", "OLD.flag", {"a": 1})
    assert _git(repo, "init", "-q").returncode == 0
    _git(repo, "add", "-f", "data/.gate_key")
    assert _git(repo, "commit", "-q", "-m", "x").returncode == 0
    arch = tmp_path / "burned"
    before = (repo / "data" / ".gate_key").read_bytes()
    assert rk.main(["--data-dir", str(repo / "data"), "--archive-dir", str(arch), "--apply"]) == 1
    assert (repo / "data" / ".gate_key").read_bytes() == before and "still TRACKED by git" in capsys.readouterr().out
    _git(repo, "rm", "-q", "--cached", "data/.gate_key")
    assert rk.main(["--data-dir", str(repo / "data"), "--archive-dir", str(arch), "--apply"]) == 0
    assert (repo / "data" / ".gate_key").read_bytes() != before


def test_an_archive_that_contains_the_repository_is_refused_and_an_existing_archive_keeps_its_mode(data, tmp_path, capsys):
    assert rk.main(["--data-dir", str(data), "--archive-dir", str(config.ROOT.parent), "--apply"]) == 1
    assert "CONTAINS" in capsys.readouterr().out
    arch = tmp_path / "mine"
    arch.mkdir()
    os.chmod(arch, 0o750)
    assert rk.main(["--data-dir", str(data), "--archive-dir", str(arch), "--apply"]) == 0
    assert stat.S_IMODE(arch.stat().st_mode) == 0o750                           # a directory the owner already had is not chmod-ed
