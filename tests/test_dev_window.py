"""D-114: the development window - a signed, 8 h, GET-only permission for the BUILDER's own fetcher (tools/dev_probe.py). Nothing here touches a real host: the guard is exercised with a patched
real_host(), the probe with an injected fetcher, and one real-Chromium test runs against the local mock."""
import json
import os
import time
from types import SimpleNamespace

import pytest
import requests

from core import block_detector as bd
from core import code_hash, config, fetch, rate_limiter, request_budget, site_guard
from tools import dev_probe, open_dev_window
from tests.test_site_maintenance import chromium_site  # noqa: F401  (fixture: a logged-in Chromium session against the mock, loopback treated as a real host)

REAL = "forum.example"


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.delenv("DARKWATCH_LEDGER_PHASE", raising=False)
    monkeypatch.setattr(site_guard, "_ACTIVE_DEV_WINDOW", None)
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    monkeypatch.setattr(site_guard, "real_host", lambda: REAL)
    monkeypatch.setattr(dev_probe, "site_lock_held", lambda: True)
    yield
    rate_limiter.configure(None)


def open_window(d, wid="w1"):
    site_guard.write_signed_flag(d, site_guard.DEV_WINDOW_FLAG, {"window_id": wid})
    site_guard.activate_dev_window(wid)


def age_flag(d, name, seconds):
    """Re-sign the flag as if opened `seconds` ago (the MAC covers opened_at, so rewrite it through the same code path)."""
    key = site_guard._key(site_guard._base(d))
    payload = json.loads((d / name).read_text())
    payload["opened_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds))
    payload["mac"] = site_guard._mac(key, name, site_guard._base(d), payload["nonce"], payload["opened_at"], payload["info"])
    (d / name).write_text(json.dumps(payload))


# ---------------------------------------------------------------- the guard
def test_without_a_window_the_real_host_is_refused(tmp_path):
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(f"https://{REAL}/index.php", "GET", data_dir=tmp_path)


def test_an_open_window_lets_only_the_activated_process_read_the_forum_host_with_get(tmp_path):
    site_guard.write_signed_flag(tmp_path, site_guard.DEV_WINDOW_FLAG, {"window_id": "w1"})
    with pytest.raises(site_guard.RealSiteRefused):                                  # the flag alone permits nothing: this process is not the probe
        site_guard.check_url_allowed(f"https://{REAL}/index.php", "GET", data_dir=tmp_path)
    site_guard.activate_dev_window("w1")
    site_guard.check_url_allowed(f"https://{REAL}/index.php", "GET", data_dir=tmp_path)
    site_guard.check_url_allowed(f"https://{REAL}/index.php", "HEAD", data_dir=tmp_path)
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        for kw in ({}, {"allow_login_post": True}, {"write_ok": True}):             # not even the login / reply layer's own permissions
            with pytest.raises(site_guard.RealSiteRefused):
                site_guard.check_url_allowed(f"https://{REAL}/member.php", method, data_dir=tmp_path, **kw)
    for url in ("https://other.example/x", "https://t.me/channel", f"https://{REAL}.evil.example/x", f"https://user@{REAL}/x"):
        with pytest.raises(site_guard.RealSiteRefused):
            site_guard.check_url_allowed(url, "GET", data_dir=tmp_path)


def test_the_window_is_not_the_pilot_or_session_gate(tmp_path):
    open_window(tmp_path)
    assert site_guard.dev_window_gate_open(tmp_path)
    assert not site_guard.gate_open(tmp_path) and not site_guard.reply_switch_on(tmp_path) and not site_guard.session_flag_open(tmp_path)   # replies / vision / image fetch / Discord never see it
    assert not (tmp_path / site_guard.DONE_FLAG).exists()                                                                                        # PILOT_DONE.flag untouched


def test_a_wrong_activation_id_a_forged_flag_a_foreign_data_dir_and_an_expired_window_open_nothing(tmp_path):
    site_guard.write_signed_flag(tmp_path, site_guard.DEV_WINDOW_FLAG, {"window_id": "w1"})
    site_guard.activate_dev_window("w2")
    assert not site_guard.dev_window_gate_open(tmp_path)
    site_guard.activate_dev_window("w1")
    assert site_guard.dev_window_gate_open(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    (other / site_guard.DEV_WINDOW_FLAG).write_text((tmp_path / site_guard.DEV_WINDOW_FLAG).read_text())
    assert site_guard.dev_window_info(other) is None                                                                                           # signed for ANOTHER data dir
    flag = tmp_path / site_guard.DEV_WINDOW_FLAG
    flag.write_text(flag.read_text().replace("w1", "w9"))
    assert site_guard.dev_window_info(tmp_path) is None and not site_guard.dev_window_gate_open(tmp_path)                                      # edited info: the MAC no longer matches
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / site_guard.DEV_WINDOW_FLAG).write_text(json.dumps({"name": site_guard.DEV_WINDOW_FLAG, "info": {"window_id": "w1"}}))
    assert site_guard.dev_window_info(tmp_path / "x") is None                                                                                  # hand-made flag


def test_the_window_expires_after_8_hours_not_6(tmp_path):
    open_window(tmp_path)
    age_flag(tmp_path, site_guard.DEV_WINDOW_FLAG, 7 * 3600)
    assert site_guard.dev_window_gate_open(tmp_path)                                                                                           # longer than the 6 h pilot / session gates
    age_flag(tmp_path, site_guard.DEV_WINDOW_FLAG, 8 * 3600 + 60)
    assert not site_guard.dev_window_gate_open(tmp_path)
    assert config.DEV_WINDOW_TTL_S == 8 * 3600


def test_a_day_stop_shuts_the_window_for_today_only(tmp_path):
    open_window(tmp_path)
    site_guard.write_dev_day_stop(tmp_path, "test stop")
    assert site_guard.dev_day_stop(tmp_path) == "test stop" and not site_guard.dev_window_gate_open(tmp_path)
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(f"https://{REAL}/index.php", "GET", data_dir=tmp_path)
    assert site_guard.dev_day_stop(tmp_path, today="2099-01-01") is None                                                                       # the next UTC day it no longer counts
    assert oct(os.stat(tmp_path / site_guard.DEV_DAY_STOP).st_mode & 0o777) == "0o600"


def test_close_removes_the_window(tmp_path):
    open_window(tmp_path)
    assert site_guard.close_dev_window(tmp_path) and not site_guard.dev_window_gate_open(tmp_path)


# ---------------------------------------------------------------- paths
@pytest.mark.parametrize("path", ["index.php", "//evil.example/x", "https://evil.example/", "/a b", "/a\\b", "/a\nb", "/x@y", "/member.php?action=logout&logoutkey=1", "/misc.php?action=markread",
                                  "/newreply.php?action=do_newreply", "/report.php?pid=1", "/x?my_post_key=abc", "/a?submit=1", None, 5])
def test_unsafe_paths_are_refused(path):
    with pytest.raises(dev_probe.ProbeRefused):
        dev_probe.safe_path(path)


def test_normal_forum_paths_pass():
    for path in ("/index.php", "/Forum-Databases?page=2", "/Thread-Some-Title-123", "/member.php?action=login"):
        assert dev_probe.safe_path(path) == path


# ---------------------------------------------------------------- the probe (fake fetcher)
def fake(statuses, calls):
    queue = list(statuses)

    def fetcher(url, **kw):
        calls.append(url)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(status=item, final_url=url, html="<html><title>x</title></html>" if item < 500 else "<html>err</html>", subresources=3)
    return fetcher


def run(tmp_path, paths, statuses, **kw):
    calls = []
    out = dev_probe.probe(paths, data_dir=tmp_path, base_url=f"https://{REAL}", session_path=str(tmp_path / "s.json"), session_check=False,
                          fetcher=fake(statuses, calls), note_dir=tmp_path / "notes", **kw)
    return out, calls


def test_probe_refuses_without_an_open_window_and_without_the_site_lock(tmp_path, monkeypatch):
    with pytest.raises(dev_probe.ProbeRefused, match="not open"):
        run(tmp_path, ["/a"], [200])
    open_window(tmp_path)
    site_guard.activate_dev_window(None)
    monkeypatch.setattr(dev_probe, "site_lock_held", lambda: False)
    with pytest.raises(dev_probe.ProbeRefused, match="site lock"):
        run(tmp_path, ["/a"], [200])


def test_probe_reads_pages_saves_them_0600_and_writes_a_note_without_page_text(tmp_path):
    open_window(tmp_path)
    out, calls = run(tmp_path, ["/index.php", "/Forum-Databases?page=1"], [200, 200])
    assert out["stopped"] is None and [r["status"] for r in out["rows"]] == [200, 200] and calls == [f"https://{REAL}/index.php", f"https://{REAL}/Forum-Databases?page=1"]
    saved = sorted((tmp_path / "dev_pages").glob("*.html"))
    assert len(saved) == 2 and all(oct(f.stat().st_mode & 0o777) == "0o600" for f in saved) and oct((tmp_path / "dev_pages").stat().st_mode & 0o777) == "0o700"
    note = (tmp_path / "notes").glob("devrun_*.md")
    text = next(note).read_text()
    assert "/index.php" in text and "<title>" not in text and "stopped: no" in text


@pytest.mark.parametrize("exc, kind", [(bd.BlockedError("challenge_or_block_page"), "block"), (bd.SiteMaintenance("site under maintenance: x"), "maintenance")])
def test_a_block_or_maintenance_is_a_hard_stop_for_the_day_and_nothing_else_is_read(tmp_path, exc, kind):
    open_window(tmp_path)
    out, calls = run(tmp_path, ["/a", "/b", "/c"], [200, exc, 200])
    assert out["stopped"].startswith(kind) and out["hard"] and len(calls) == 2
    assert site_guard.dev_day_stop(tmp_path) and not site_guard.dev_window_gate_open(tmp_path)
    with pytest.raises(dev_probe.ProbeRefused, match="hard stop"):
        run(tmp_path, ["/a"], [200])


def test_two_consecutive_5xx_stop_the_day_but_one_5xx_between_good_pages_does_not(tmp_path):
    open_window(tmp_path)
    out, calls = run(tmp_path, ["/a", "/b", "/c", "/d"], [200, 503, 200, 200])
    assert out["stopped"] is None and len(calls) == 4 and not site_guard.dev_day_stop(tmp_path)
    out, calls = run(tmp_path, ["/a", "/b", "/c"], [503, 502, 200])
    assert out["stopped"] == "2 consecutive HTTP 5xx" and out["hard"] and len(calls) == 2 and site_guard.dev_day_stop(tmp_path)


def test_5xx_raised_as_an_http_status_error_counts_too(tmp_path):
    open_window(tmp_path)
    out, calls = run(tmp_path, ["/a", "/b", "/c"], [fetch.HttpStatusError("HTTP 503", status=503), fetch.HttpStatusError("HTTP 500", status=500), 200])
    assert out["stopped"] == "2 consecutive HTTP 5xx" and len(calls) == 2


def test_budget_exhaustion_ends_the_run_without_a_day_stop(tmp_path):
    open_window(tmp_path)
    out, calls = run(tmp_path, ["/a", "/b"], [request_budget.BudgetExhausted("hour", 60), 200])
    assert out["stopped"].startswith("BudgetExhausted") and not out["hard"] and not site_guard.dev_day_stop(tmp_path) and len(calls) == 1


def test_a_404_is_just_a_failed_page(tmp_path):
    open_window(tmp_path)
    out, calls = run(tmp_path, ["/a", "/b"], [404, 200])
    assert out["stopped"] is None and len(calls) == 2


def test_the_probe_does_not_set_caps_of_its_own(tmp_path):
    open_window(tmp_path)
    run(tmp_path, ["/a"], [200])
    assert rate_limiter._state["pilot_cap"] is None            # only the global budget (120 / h, 1500 / day) and the read interval apply
    assert config.READ_MAX_PER_HOUR == 120 and config.READ_MAX_PER_DAY == 1500


def test_an_invalid_session_stops_the_probe_without_a_relogin(tmp_path, monkeypatch):
    from adapters.darkforums import auth
    open_window(tmp_path)
    monkeypatch.setattr(auth, "check_session", lambda *a, **k: auth.SessionStatus(False, "session expired or invalid"))
    monkeypatch.setattr(auth, "login", lambda *a, **k: pytest.fail("the window never logs in"))
    calls = []
    out = dev_probe.probe(["/a"], data_dir=tmp_path, base_url=f"https://{REAL}", session_path="x", fetcher=fake([200], calls), note_dir=tmp_path / "n")
    assert out["stopped"].startswith("session invalid") and not calls and not out["hard"]


# ---------------------------------------------------------------- the opening tool and the acceptance cache
class Runner:
    def __init__(self, accept_ok=True):
        self.cmds, self.accept_ok = [], accept_ok

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        text = " ".join(map(str, cmd))
        if "run_acceptance" in text:
            return SimpleNamespace(returncode=0 if self.accept_ok else 1, stdout="RESULT: PASS" if self.accept_ok else "FAIL x", stderr="")
        if cmd[:2] == ["git", "tag"]:
            return SimpleNamespace(returncode=0, stdout="\n".join(f"phase-{n}-done" for n in range(1, 13)), stderr="")
        if cmd[:2] == ["git", "rev-parse"]:
            return SimpleNamespace(returncode=0, stdout="abc123\n", stderr="")
        if "site_lock.sh" in text:
            return SimpleNamespace(returncode=0, stdout="LOCKED\nholder=claude\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.fixture
def opener_env(monkeypatch):
    monkeypatch.setattr(open_dev_window.gate, "check_real_url", lambda: (True, "set"))
    monkeypatch.setattr(open_dev_window.gate, "check_env_clean", lambda: (True, "clean"))
    state = {"hash": "h1", "clean": True}
    monkeypatch.setattr(code_hash, "code_hash", lambda: state["hash"])
    monkeypatch.setattr(code_hash, "is_clean", lambda: state["clean"])
    return state


def ran_acceptance(runner):
    return any("run_acceptance" in " ".join(map(str, c)) for c in runner.cmds)


def test_open_writes_a_signed_8h_window_and_the_dry_run_writes_nothing(tmp_path, opener_env):
    runner = Runner()
    assert open_dev_window.main(["--data-dir", str(tmp_path)], runner=runner) == 0 and not (tmp_path / site_guard.DEV_WINDOW_FLAG).exists()
    assert open_dev_window.main(["--data-dir", str(tmp_path), "--open"], runner=runner) == 0
    info = site_guard.dev_window_info(tmp_path)
    assert info and info["window_id"].startswith("w") and info["git_head"] == "abc123" and info["code_hash"] == "h1"
    assert not site_guard.gate_open(tmp_path) and not (tmp_path / site_guard.GATE_FLAG).exists() and not (tmp_path / site_guard.REPLY_ON_FLAG).exists()
    assert open_dev_window.main(["--data-dir", str(tmp_path), "--close"]) == 0 and site_guard.dev_window_info(tmp_path) is None


def test_the_recorded_acceptance_is_reused_while_the_code_hash_is_unchanged(tmp_path, opener_env):
    assert open_dev_window.main(["--data-dir", str(tmp_path), "--record-acceptance"], runner=Runner()) == 0
    runner = Runner()
    assert open_dev_window.main(["--data-dir", str(tmp_path)], runner=runner) == 0 and not ran_acceptance(runner)       # reused: no new run
    opener_env["hash"] = "h2"                                                                                         # code changed
    runner = Runner()
    assert open_dev_window.main(["--data-dir", str(tmp_path)], runner=runner) == 0 and ran_acceptance(runner)
    opener_env["hash"], opener_env["clean"] = "h1", False                                                             # same hash but a dirty tree: not trusted
    runner = Runner()
    open_dev_window.main(["--data-dir", str(tmp_path)], runner=runner)
    assert ran_acceptance(runner)


def test_a_failed_acceptance_run_is_never_recorded_and_closes_the_door(tmp_path, opener_env):
    assert open_dev_window.main(["--data-dir", str(tmp_path), "--record-acceptance"], runner=Runner(accept_ok=False)) == 1
    assert not (tmp_path / code_hash.ACCEPTANCE_FLAG).exists()
    assert open_dev_window.main(["--data-dir", str(tmp_path), "--open"], runner=Runner(accept_ok=False)) == 1 and site_guard.dev_window_info(tmp_path) is None


def test_a_forged_acceptance_record_is_not_reused(tmp_path, opener_env):
    (tmp_path / code_hash.ACCEPTANCE_FLAG).write_text(json.dumps({"name": code_hash.ACCEPTANCE_FLAG, "info": {"code_hash": "h1"}, "mac": "0" * 64, "nonce": "n", "opened_at": "2026-01-01T00:00:00Z"}))
    runner = Runner()
    open_dev_window.main(["--data-dir", str(tmp_path)], runner=runner)
    assert ran_acceptance(runner)


def test_a_block_flag_keeps_the_window_closed(tmp_path, opener_env):
    (tmp_path / "BLOCKED.flag").write_text("x")
    assert open_dev_window.main(["--data-dir", str(tmp_path), "--open"], runner=Runner()) == 1 and site_guard.dev_window_info(tmp_path) is None


def test_the_code_hash_ignores_notes_and_follows_code():
    h = code_hash.code_hash()
    assert h and len(h) == 64 and h == code_hash.code_hash()


# ---------------------------------------------------------------- real Chromium against the mock (the whole path: guard, ledger, rate limiter)
def test_chromium_the_window_reads_with_get_writes_the_ledger_and_refuses_a_post(chromium_site, monkeypatch, tmp_path):   # noqa: F811
    site, mock, session_path = chromium_site
    (site / site_guard.SESSION_GATE_FLAG).unlink()
    site_guard.activate_session(None)
    monkeypatch.setattr(site_guard, "real_host", lambda: "127.0.0.1")
    monkeypatch.setitem(rate_limiter.KIND_RANGES, "read", (0.0, 0.0))
    open_window(site, "wc")
    before = site_guard.ledger_total(site)[0]
    out = dev_probe.probe(["/Forum-Databases?page=1"], data_dir=site, base_url=mock.base_url, session_path=session_path, session_check=False, note_dir=tmp_path / "n")
    assert out["stopped"] is None and out["rows"][0]["status"] == 200 and out["ledger_after"] > before
    assert any(r.get("purpose") == "page read" and r.get("phase") == "devwindow:wc" for r in site_guard.ledger_read(site))
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/member.php", method="POST", data={"a": "b"}, session_path=session_path, data_dir=site, allow_login_post=True)
    requests.post(mock.base_url + "/__mock/control", json={"mode": "maintenance_503"}, timeout=5)
    out = dev_probe.probe(["/Forum-Databases?page=1", "/Forum-Databases?page=2"], data_dir=site, base_url=mock.base_url, session_path=session_path, session_check=False, note_dir=tmp_path / "n")
    assert out["hard"] and out["stopped"].startswith("maintenance") and len(out["rows"]) == 1 and site_guard.dev_day_stop(site)
    assert not (site / "BLOCKED.flag").exists()


# ---------------------------------------------------------------- audit M5: the day stop fails closed, the 5xx streak persists
def test_audit_m5_an_unreadable_or_forged_stop_file_counts_as_a_stop_and_a_failed_write_still_stops_this_process(tmp_path, monkeypatch):
    open_window(tmp_path)
    (tmp_path / site_guard.DEV_DAY_STOP).write_text("")
    assert "treated as stopped" in site_guard.dev_day_stop(tmp_path) and not site_guard.dev_window_gate_open(tmp_path)
    (tmp_path / site_guard.DEV_DAY_STOP).write_text(json.dumps({"name": site_guard.DEV_DAY_STOP, "info": {"date": "2000-01-01", "reason": "old"}, "mac": "0" * 64, "nonce": "n", "opened_at": "x"}))
    assert site_guard.dev_day_stop(tmp_path)                                                       # forged "old" record is not believed
    (tmp_path / site_guard.DEV_DAY_STOP).unlink()
    assert site_guard.dev_window_gate_open(tmp_path)
    monkeypatch.setattr(site_guard, "write_signed_flag", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    site_guard.write_dev_day_stop(tmp_path, "block")
    assert site_guard.dev_day_stop(tmp_path) == "block" and not site_guard.dev_window_gate_open(tmp_path)


def test_audit_m5_one_5xx_in_each_of_two_runs_is_two_consecutive_5xx(tmp_path):
    open_window(tmp_path)
    out, _ = run(tmp_path, ["/a"], [503])
    assert out["stopped"] is None and site_guard.dev_5xx_streak(tmp_path) == 1
    out, _ = run(tmp_path, ["/b", "/c"], [502, 200])
    assert out["stopped"] == "2 consecutive HTTP 5xx" and out["hard"] and site_guard.dev_5xx_streak(tmp_path) == 0   # a day stop starts the next day fresh


def test_audit_m5_a_good_page_resets_the_streak_and_a_corrupt_streak_file_counts_as_one(tmp_path):
    open_window(tmp_path)
    run(tmp_path, ["/a"], [503])
    run(tmp_path, ["/b"], [200])
    assert site_guard.dev_5xx_streak(tmp_path) == 0
    (tmp_path / site_guard.DEV_STREAK_FILE).write_text("garbage")
    assert site_guard.dev_5xx_streak(tmp_path) == 1


def test_audit_m4_the_code_hash_counts_docs_and_requirements_but_not_evidence_notes(monkeypatch):
    seen = {}

    def fake_git(args):
        from types import SimpleNamespace
        return SimpleNamespace(returncode=0, stdout="100644 aaa 0\tcore/a.py\n100644 bbb 0\tdocs/x.md\n100644 ccc 0\trequirements.txt\n100644 ddd 0\tevidence/note.md\n100644 eee 0\tevidence/tool.py\n")
    monkeypatch.setattr(code_hash, "_git", fake_git)
    base = code_hash.code_hash()
    for changed in ("docs/x.md", "requirements.txt", "evidence/tool.py"):
        monkeypatch.setattr(code_hash, "_git", lambda a, c=changed: __import__("types").SimpleNamespace(returncode=0, stdout=fake_git(a).stdout.replace(f"\t{c}", f"\t{c}").replace("aaa", "aaa") .replace({"docs/x.md": "bbb", "requirements.txt": "ccc", "evidence/tool.py": "eee"}[c], "zzz")))
        assert code_hash.code_hash() != base, changed
    monkeypatch.setattr(code_hash, "_git", lambda a: __import__("types").SimpleNamespace(returncode=0, stdout=fake_git(a).stdout.replace("ddd", "zzz")))
    assert code_hash.code_hash() == base                                                           # an evidence note changes nothing
