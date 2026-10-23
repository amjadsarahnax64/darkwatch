"""Real-site request ledger (data/real_site_requests.jsonl): written by the ONE guarded fetch path BEFORE a request leaves; host only; backfill of the 6 phase-6 contacts; pilot tools refuse without it."""
import json

import pytest

from core import site_guard
from tools import backfill_real_site_ledger, preflight_window, run_pilot


def test_a_real_request_is_ledgered_before_it_leaves_host_only_and_loopback_is_not(tmp_path):
    rid = site_guard.note_real_request("https://forum.example.invalid/Thread-1?secret=1#x", tmp_path, "POST", "login/reply POST")
    assert site_guard.note_real_request("http://127.0.0.1:8765/x", tmp_path) is None
    site_guard.note_real_response(tmp_path, rid, 403)
    rows = [json.loads(x) for x in (tmp_path / site_guard.LEDGER_NAME).read_text().splitlines()]
    assert [r["event"] for r in rows] == ["request", "response"] and rows[0]["host"] == "forum.example.invalid" and rows[0]["method"] == "POST" and rows[1]["status_class"] == "4xx"
    blob = json.dumps(rows)
    assert "secret" not in blob and "Thread-1" not in blob and "http" not in blob            # no URL, path, query or body
    assert site_guard.ledger_total(tmp_path)[0] == 1


def test_the_request_is_refused_when_the_ledger_cannot_be_written(tmp_path):
    (tmp_path / site_guard.LEDGER_NAME).mkdir()                      # a directory where the file should be
    with pytest.raises(site_guard.LedgerError):
        site_guard.note_real_request("https://forum.example.invalid/", tmp_path)


def test_ledger_missing_or_corrupt_is_an_error_not_zero(tmp_path):
    with pytest.raises(site_guard.LedgerError):
        site_guard.ledger_total(tmp_path)
    (tmp_path / site_guard.LEDGER_NAME).write_text('{"event": "request"}\nnot json\n')
    with pytest.raises(site_guard.LedgerError):
        site_guard.ledger_total(tmp_path)


def test_backfill_writes_the_six_historical_contacts_once(tmp_path):
    (tmp_path / "capture_request_count.txt").write_text("6")
    assert backfill_real_site_ledger.main(["--data-dir", str(tmp_path)]) == 0
    assert backfill_real_site_ledger.main(["--data-dir", str(tmp_path)]) == 0       # idempotent
    total, hist, last = site_guard.ledger_total(tmp_path)
    assert (total, hist) == (6, 6) and last.startswith("2026-10-17")
    rows = site_guard.ledger_read(tmp_path)
    assert all(r["historical"] and r["ts_approx"] and r["host"] == "darkforums.as" for r in rows) and sum(r["method"] == "POST" for r in rows) == 1


def test_backfill_refuses_when_the_count_file_disagrees(tmp_path):
    (tmp_path / "capture_request_count.txt").write_text("7")
    assert backfill_real_site_ledger.main(["--data-dir", str(tmp_path)]) == 2 and not (tmp_path / site_guard.LEDGER_NAME).exists()


def test_run_pilot_real_mode_refuses_without_the_ledger_and_prints_the_total_with_it(tmp_path, capsys):
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    args = ["--data-dir", str(tmp_path), "--db", str(tmp_path / "d.db"), "--base-url", "https://forum.example.invalid"]
    ran = []
    assert run_pilot.main(args, runner=lambda *a, **k: ran.append(1)) == 2 and not ran
    assert "ledger missing" in capsys.readouterr().out
    (tmp_path / "capture_request_count.txt").write_text("6")
    backfill_real_site_ledger.main(["--data-dir", str(tmp_path)])
    run_pilot.refusals(type("A", (), {"rehearsal": False, "base_url": "https://forum.example.invalid", "db": str(tmp_path / "d.db")})(), tmp_path)
    assert "6 contacts so far" in capsys.readouterr().out


def test_preflight_fails_without_the_ledger_and_shows_the_total_with_it(tmp_path):
    (tmp_path / "x.db").write_bytes(b"")
    res = preflight_window.run_checks(str(tmp_path / "x.db"), str(tmp_path))
    assert any(level == "FAIL" and "ledger" in text for level, text in res)
    (tmp_path / "capture_request_count.txt").write_text("6")
    backfill_real_site_ledger.main(["--data-dir", str(tmp_path)])
    res = preflight_window.run_checks(str(tmp_path / "x.db"), str(tmp_path))
    assert any(level == "OK" and "6 contacts ever" in text for level, text in res)
