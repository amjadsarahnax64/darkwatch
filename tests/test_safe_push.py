"""D-114: tools/safe_push.py aborts the push when any secret / data check fails. Real git repositories in a temp dir (a local bare repo plays GitHub); no network."""
import subprocess

import pytest

from tools import safe_push


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True, text=True, check=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    remote.mkdir()
    work.mkdir()
    git(remote, "init", "--bare", "-b", "main")
    git(work, "init", "-b", "main")
    (work / "core").mkdir()
    (work / "core" / "a.py").write_text("x = 1\n")
    (work / "data").mkdir()
    (work / "data" / "PILOT_DONE.flag").write_text("{}")
    git(work, "add", "-A")
    git(work, "commit", "-m", "base")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "origin", "main")
    monkeypatch.setattr(safe_push, "ROOT", work)
    return work


def commit(work, files):
    for name, text in files.items():
        p = work / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    git(work, "add", "-f", "-A")
    git(work, "commit", "-m", "change")


def test_a_clean_ordinary_change_passes_and_pushes(repo):
    commit(repo, {"core/b.py": "y = 2\n", "docs/n.md": "note\n"})
    assert safe_push.check(allow_new_toplevel=("docs",)) == []
    assert safe_push.main(["--push", "--allow-new-toplevel", "docs"]) == 0
    assert git(repo, "rev-parse", "HEAD").stdout == git(repo, "rev-parse", "origin/main").stdout


@pytest.mark.parametrize("name", [".env", ".env.local", "data/darkwatch.db", "data/.gate_key", "core/samples/page.html", "data/block_evidence/x.json", "core/dev_pages/p.html", "x/session_state.json",
                                  "core/storage_state.json", "data/real_site_requests.jsonl", "core/a.sqlite", "core/id_rsa", "core/backups/x.sql", "core/DEV_WINDOW_OPEN.flag", "core/dump.zip"])
def test_a_forbidden_path_aborts_the_push(repo, name):
    commit(repo, {name: "x"})
    problems = safe_push.check()
    assert any("forbidden path" in p for p in problems)
    assert safe_push.main(["--push"]) == 1
    assert git(repo, "rev-parse", "HEAD").stdout != git(repo, "rev-parse", "origin/main").stdout


@pytest.mark.parametrize("line", ["WEBHOOK = 'https://discord.com/api/" + "webhooks/123456789/AbCdEf_ghIJ-klmn'", "t = 'ghp_" + "a" * 36 + "'", "t = 'github_pat_" + "b" * 30 + "'",
                                  "h = 'Authorization: Bearer abcdefghijklmnop'", "-----BEGIN RSA PRIVATE KEY-----", "u = 'https://user:secretpw@host.example/x'", "k = 'sk-" + "c" * 30 + "'"])
def test_a_secret_in_an_added_line_aborts_the_push_and_is_masked(repo, line, capsys):
    commit(repo, {"core/c.py": line + "\n"})
    problems = safe_push.check()
    assert any("secret-looking" in p for p in problems)
    joined = " ".join(problems)
    assert "a" * 30 not in joined and "secretpw" not in joined and "sk-" not in joined and "webhooks" not in joined and "xox" not in joined and "AKIA" not in joined   # file + pattern name only (audit M2)


def test_a_new_top_level_directory_needs_an_explicit_allowance(repo):
    commit(repo, {"newdir/x.py": "z = 1\n"})
    assert any("new top-level" in p for p in safe_push.check())
    assert safe_push.check(allow_new_toplevel=("newdir",)) == []


def test_a_dirty_tree_nothing_to_push_and_a_behind_branch_abort(repo, tmp_path):
    assert any("nothing to push" in p for p in safe_push.check())
    commit(repo, {"core/d.py": "1\n"})
    (repo / "core" / "dirty.py").write_text("x")
    assert any("not clean" in p for p in safe_push.check())
    (repo / "core" / "dirty.py").unlink()
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "remote.git"), str(other)], check=True)
    commit(other, {"core/e.py": "2\n"})
    git(other, "push", "origin", "main")
    git(repo, "fetch", "origin")
    assert any("behind" in p for p in safe_push.check())


def test_a_tracked_data_file_other_than_the_long_tracked_flag_aborts(repo):
    git(repo, "add", "-f", "data/.gate_key") if (repo / "data" / ".gate_key").exists() else None
    (repo / "data" / "leftover.txt").write_text("x")
    git(repo, "add", "-f", "data/leftover.txt")
    git(repo, "commit", "-m", "oops")
    problems = safe_push.check()
    assert any("tracked data file: data/leftover.txt" in p for p in problems) and any("forbidden path" in p for p in problems)


def test_the_push_output_mask_hides_tokens_and_userinfo():
    out = safe_push.mask("remote: https://user:tok@github.com/x ghp_" + "z" * 30 + " Bearer abc.def")
    assert "tok@" not in out and "ghp_zzz" not in out and "abc.def" not in out


def test_audit_h1_a_secret_or_forbidden_file_added_in_one_commit_and_removed_in_the_next_is_still_caught(repo):
    commit(repo, {"core/t.py": "t = 'ghp_" + "q" * 36 + "'\n", "data/x.db": "x"})
    git(repo, "rm", "-q", "-f", "core/t.py", "data/x.db")
    git(repo, "commit", "-m", "remove again")
    problems = safe_push.check()
    assert any("github token" in p and "core/t.py" in p for p in problems) and any("forbidden path" in p and "data/x.db" in p for p in problems)


def test_audit_m1_non_ascii_directory_names_do_not_hide_a_forbidden_file(repo):
    commit(repo, {"\u00e9/.env": "A=1", "\u00e9/x.db": "x", "core/\u00e9.pem": "x"})
    problems = " ".join(safe_push.check())
    assert ".env" in problems and "x.db" in problems and ".pem" in problems


def test_audit_m3_only_the_checked_branch_may_be_pushed(repo):
    git(repo, "checkout", "-q", "-b", "other")
    commit(repo, {"core/o.py": "1\n"})
    assert any("current branch" in p for p in safe_push.check())
    assert safe_push.main(["--push"]) == 1


def test_d116_only_the_checkers_own_fixture_file_may_hold_fake_secrets(repo):
    fake = "t = 'ghp_" + "w" * 36 + "'\n"
    commit(repo, {"tests/test_safe_push.py": fake})
    assert safe_push.check(allow_new_toplevel=("tests",)) == []
    commit(repo, {"tests/test_other.py": fake})
    assert any("github token" in p and "test_other.py" in p for p in safe_push.check(allow_new_toplevel=("tests",)))
