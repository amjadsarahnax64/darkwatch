"""Step 7 (P12-E): Discord only for CRITICAL Palestine leaks, compact, no leak content, hourly cap with '+N suppressed'."""
import pytest

from adapters.darkforums.thread_scraper import ThreadData
from core import config, db, dedup, palestine_notify, palestine_pipeline

SENT = []
SECRET_TITLE = "Customer list of Secret Company Ltd with phone 0599123456"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    path = tmp_path / "d.db"
    db.init_db(path)
    c = db.connect(path)
    site = dedup.ensure_site(c)
    for i in range(1, 12):
        dedup.store_thread(c, site, ThreadData(source_post_id=f"t-{i}", tid=str(i), url=f"http://127.0.0.1:8765/Thread-{i}", title=SECRET_TITLE, body_text="body " + SECRET_TITLE))
    c.row_factory = __import__("sqlite3").Row
    SENT.clear()
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda m: SENT.append(m) or True)
    yield c
    c.close()


def leak(conn, i):
    return conn.execute("SELECT * FROM leaks WHERE id = ?", (i,)).fetchone()


def test_a_normal_severity_palestine_leak_is_dashboard_only(conn, tmp_path):
    assert palestine_pipeline.raise_alert(conn, leak(conn, 1), 5, data_dir=tmp_path) is True
    assert SENT == []


def test_a_critical_one_sends_one_compact_message_without_any_leak_content(conn, tmp_path):
    palestine_pipeline.raise_alert(conn, leak(conn, 1), 9, data_dir=tmp_path)
    assert len(SENT) == 1
    msg = SENT[0]
    assert msg.startswith("[DarkWatch][CRITICAL] palestine leak") and "leak=1" in msg and "score=9" in msg and "/leaks/1" in msg
    assert "Secret" not in msg and "0599" not in msg and "Customer" not in msg and len(msg) < 200
    palestine_pipeline.raise_alert(conn, leak(conn, 1), 9, data_dir=tmp_path)  # the same leak again (a later pass): never twice
    assert len(SENT) == 1


def test_an_upgrade_from_normal_to_critical_notifies_once(conn, tmp_path):
    palestine_pipeline.raise_alert(conn, leak(conn, 2), 4, data_dir=tmp_path)
    assert SENT == []
    palestine_pipeline.raise_alert(conn, leak(conn, 2), 9, data_dir=tmp_path)
    assert len(SENT) == 1
    assert conn.execute("SELECT severity FROM alerts WHERE leak_id = 2").fetchone()[0] == "critical"


def test_the_hourly_cap_suppresses_and_the_next_message_announces_how_many(conn, tmp_path, monkeypatch):
    cap = config.DISCORD_PALESTINE_MAX_PER_HOUR
    for i in range(1, cap + 4):
        palestine_pipeline.raise_alert(conn, leak(conn, i), 9, data_dir=tmp_path)
    assert len(SENT) == cap  # 3 more critical leaks stayed dashboard-only
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE severity = 'critical'").fetchone()[0] == cap + 3  # all of them exist in the database
    assert int(conn.execute("SELECT value FROM checkpoints WHERE key = 'discord_palestine_suppressed'").fetchone()[0]) == 3
    # a new window: the next message carries the suppressed count and the counter resets
    import sqlite3
    budget = sqlite3.connect(tmp_path / "request_budget.db")
    budget.execute("UPDATE request_log SET ts = ts - 3700 WHERE kind = 'discord_palestine'")  # the sent messages are now an hour and more old
    budget.commit()
    budget.close()
    palestine_pipeline.raise_alert(conn, leak(conn, cap + 4), 9, data_dir=tmp_path)
    assert "suppressed_before=3" in SENT[-1]
    assert int(conn.execute("SELECT value FROM checkpoints WHERE key = 'discord_palestine_suppressed'").fetchone()[0]) == 0


def test_a_failing_discord_never_stops_the_pipeline_and_is_retried_by_a_later_pass(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda m: (_ for _ in ()).throw(RuntimeError("down")))
    assert palestine_pipeline.raise_alert(conn, leak(conn, 3), 9, data_dir=tmp_path) is True
    SENT.clear()
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda m: SENT.append(m) or True)
    palestine_pipeline.raise_alert(conn, leak(conn, 3), 9, data_dir=tmp_path)
    assert len(SENT) == 1


def test_only_palestine_critical_goes_to_discord_the_policy_module_has_no_other_senders():
    import pathlib
    text = (pathlib.Path(config.ROOT) / "core" / "palestine_notify.py").read_text()
    assert text.count("NOTIFY or discord_notify.send_alert") == 1
