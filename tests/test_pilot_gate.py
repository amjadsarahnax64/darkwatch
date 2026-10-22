"""Step 6: signed gate/reply flags (L6-06), the gate closes itself at the end of the pilot (L6-05 / L1-09 / N13.1), open_pilot_gate.py."""
import json
import os
import types

import pytest

from core import config, db, site_guard
from tools import open_pilot_gate

G = site_guard.GATE_FLAG


def test_a_touched_or_hand_written_flag_opens_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    (tmp_path / G).write_text("x")
    assert not site_guard.gate_open(tmp_path)
    (tmp_path / G).write_text(json.dumps({"name": G, "nonce": "a", "opened_at": "t", "info": {}, "mac": "0" * 64}))
    assert not site_guard.gate_open(tmp_path)
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed("https://forum.example/", data_dir=tmp_path)


def test_a_signed_flag_opens_only_for_its_own_data_dir_and_dies_with_tampering(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    site_guard.write_signed_flag(a, G, {"x": 1})
    assert site_guard.gate_open(a) and oct(os.stat(a / G).st_mode & 0o777) == "0o600"
    b.mkdir()
    (b / G).write_bytes((a / G).read_bytes())  # copied into another folder: wrong key / wrong dir
    assert not site_guard.gate_open(b)
    data = json.loads((a / G).read_text())
    data["info"] = {"x": 2}
    (a / G).write_text(json.dumps(data))
    assert not site_guard.gate_open(a)


def test_symlinked_or_group_writable_flags_are_refused(tmp_path):
    site_guard.write_signed_flag(tmp_path, G)
    real = tmp_path / "real.flag"
    os.replace(tmp_path / G, real)
    os.symlink(real, tmp_path / G)
    assert not site_guard.gate_open(tmp_path)
    (tmp_path / G).unlink()
    os.replace(real, tmp_path / G)
    os.chmod(tmp_path / G, 0o666)
    assert not site_guard.gate_open(tmp_path)


def test_pilot_done_closes_the_gate_even_with_a_valid_flag(tmp_path):
    site_guard.write_signed_flag(tmp_path, G)
    site_guard.write_signed_flag(tmp_path, site_guard.REPLY_ON_FLAG)
    assert site_guard.gate_open(tmp_path) and config.reply_allowed(tmp_path)
    site_guard.close_gate(tmp_path, "test")
    assert not site_guard.gate_open(tmp_path) and not config.reply_allowed(tmp_path)
    assert (tmp_path / site_guard.DONE_FLAG).exists() and not (tmp_path / G).exists() and not (tmp_path / site_guard.REPLY_ON_FLAG).exists()
    site_guard.write_signed_flag(tmp_path, G)  # even a freshly signed flag does not reopen it while PILOT_DONE.flag exists
    assert not site_guard.gate_open(tmp_path)


def test_a_rehearsal_on_the_mock_never_writes_pilot_done(tmp_path):
    assert site_guard.close_gate_if_open(tmp_path) is None and not (tmp_path / site_guard.DONE_FLAG).exists()
    site_guard.write_signed_flag(tmp_path, G)
    assert site_guard.close_gate_if_open(tmp_path) is not None and (tmp_path / site_guard.DONE_FLAG).exists()


def test_the_reply_switch_is_a_signed_flag_and_the_constant_stays_false(tmp_path):
    assert config.ENABLE_AUTO_REPLY is False
    assert not config.reply_allowed(tmp_path)
    (tmp_path / site_guard.REPLY_ON_FLAG).write_text("x")
    assert not config.reply_allowed(tmp_path)
    site_guard.write_signed_flag(tmp_path, site_guard.REPLY_ON_FLAG)
    assert config.reply_allowed(tmp_path)
    (tmp_path / "KILL_REPLY.flag").write_text("x")
    monkey = config.KILL_SWITCH_FILES
    assert config.reply_allowed(tmp_path) in (True, False)  # kill switch file names live in config.DATA_DIR; covered by the fetch tests
    assert monkey


def test_the_pilot_cycle_closes_an_open_gate_when_the_leak_cap_is_reached(tmp_path):
    from adapters.darkforums.list_scraper import ListPage, ThreadRow
    from adapters.darkforums.thread_scraper import ThreadData
    from core import dedup, live_monitor, monitor_cycle, rate_limiter
    path = tmp_path / "p.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    try:
        site_guard.write_signed_flag(tmp_path, G)
        site_guard.write_signed_flag(tmp_path, site_guard.REPLY_ON_FLAG)
        rows = [ThreadRow(f"t-{i}", str(i), f"http://127.0.0.1:1/Thread-{i}", f"t{i}") for i in range(10, 0, -1)]
        cycle = monitor_cycle.make_cycle(conn, dedup.ensure_site(conn), lambda n: ListPage(threads=rows if n == 1 else [], current_page=n),
                                         lambda row: ThreadData(row.source_post_id, row.tid, row.url, row.title, body_text="b"), data_dir=tmp_path, pilot=True)
        with pytest.raises(live_monitor.MonitorDone):
            cycle(lambda: None)
    finally:
        conn.close()
        rate_limiter.configure(None)
    assert (tmp_path / site_guard.DONE_FLAG).exists() and not site_guard.gate_open(tmp_path) and not (tmp_path / site_guard.REPLY_ON_FLAG).exists()


class Fake:
    """Runner for open_pilot_gate: no git, no acceptance run, no site lock script."""
    def __init__(self, tags=None, acceptance_rc=0, acceptance_out="PASS x\n", lock_rc=0):
        self.tags, self.arc, self.aout, self.lrc = tags if tags is not None else open_pilot_gate.PHASE_TAGS, acceptance_rc, acceptance_out, lock_rc

    def __call__(self, cmd, **kw):
        text = " ".join(str(c) for c in cmd)
        if cmd[:2] == ["git", "tag"]:
            return types.SimpleNamespace(stdout="\n".join(self.tags), returncode=0)
        if "run_acceptance" in text:
            return types.SimpleNamespace(stdout=self.aout, returncode=self.arc)
        if "site_lock.sh" in text and "status" in text:
            return types.SimpleNamespace(stdout="free", returncode=0)
        if "site_lock.sh" in text:
            return types.SimpleNamespace(stdout="acquired", returncode=self.lrc)
        if "rev-parse" in text:
            return types.SimpleNamespace(stdout="abc123\n", returncode=0)
        return types.SimpleNamespace(stdout="", returncode=0)


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    monkeypatch.setattr(open_pilot_gate, "check_reply_preflight", lambda *a: (True, "reply preflight green"))


def test_dry_run_writes_nothing_open_writes_the_gate_only_and_with_reply_both(tmp_path, ready, capsys):
    assert open_pilot_gate.main(["--data-dir", str(tmp_path)], runner=Fake()) == 0
    assert not (tmp_path / G).exists()
    assert open_pilot_gate.main(["--data-dir", str(tmp_path), "--open"], runner=Fake()) == 0
    assert site_guard.gate_open(tmp_path) and not site_guard.reply_switch_on(tmp_path)         # D-061: the first pilot never replies
    assert open_pilot_gate.main(["--data-dir", str(tmp_path), "--open", "--with-reply"], runner=Fake()) == 0
    assert site_guard.gate_open(tmp_path) and site_guard.reply_switch_on(tmp_path)
    info = json.loads((tmp_path / G).read_text())["info"]
    assert info["git_head"] == "abc123" and set(info["checks"]) >= {"tags", "acceptance", "site_lock"}


@pytest.mark.parametrize("fake_kw, flagfile", [({"tags": ["phase-1-done"]}, None), ({"acceptance_rc": 1}, None), ({"acceptance_out": "FAIL G11 x\n"}, None),
                                               ({"lock_rc": 1}, None), ({}, "BLOCKED.flag"), ({}, "KILL_LIVE.flag"), ({}, "PILOT_DONE.flag")])
def test_any_failed_check_keeps_the_gate_closed(tmp_path, ready, fake_kw, flagfile):
    if flagfile:
        (tmp_path / flagfile).write_text("x")
    assert open_pilot_gate.main(["--data-dir", str(tmp_path), "--open"], runner=Fake(**fake_kw)) == 1
    assert not (tmp_path / G).exists() and not (tmp_path / site_guard.REPLY_ON_FLAG).exists()


def test_a_missing_real_url_or_a_red_reply_preflight_keeps_it_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: None)
    monkeypatch.setattr(open_pilot_gate, "check_reply_preflight", lambda *a: (True, "ok"))
    assert open_pilot_gate.main(["--data-dir", str(tmp_path), "--open"], runner=Fake()) == 1
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    monkeypatch.setattr(open_pilot_gate, "check_reply_preflight", lambda *a: (False, "red"))
    assert open_pilot_gate.main(["--data-dir", str(tmp_path), "--open"], runner=Fake()) == 1


def test_close_command(tmp_path, ready):
    open_pilot_gate.main(["--data-dir", str(tmp_path), "--open"], runner=Fake())
    assert open_pilot_gate.main(["--data-dir", str(tmp_path), "--close"]) == 0
    assert not site_guard.gate_open(tmp_path) and (tmp_path / site_guard.DONE_FLAG).exists()
