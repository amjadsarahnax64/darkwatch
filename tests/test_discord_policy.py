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


def test_over_the_hourly_cap_the_push_waits_for_the_next_window_and_is_sent_later_in_order(conn, tmp_path, monkeypatch):
    """D-110 (owner): Palestine-critical pushes over the limit are NOT dropped / counted as suppressed: they stay discord_pending and go out when the window has room."""
    cap = config.DISCORD_PALESTINE_MAX_PER_HOUR
    for i in range(1, cap + 4):
        palestine_pipeline.raise_alert(conn, leak(conn, i), 9, data_dir=tmp_path)
    assert len(SENT) == cap                                                      # 3 more critical leaks are waiting
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE severity = 'critical'").fetchone()[0] == cap + 3      # all of them exist in the database
    assert palestine_notify.pending_ids(conn) == [cap + 1, cap + 2, cap + 3]
    assert conn.execute("SELECT value FROM checkpoints WHERE key = 'discord_palestine_suppressed'").fetchone() is None or int(conn.execute("SELECT value FROM checkpoints WHERE key = 'discord_palestine_suppressed'").fetchone()[0]) == 0
    assert palestine_notify.renotify_pending(conn, data_dir=tmp_path) == [(cap + 1, "deferred_cap")] and len(SENT) == cap       # same window: still waiting, nothing lost
    import sqlite3
    budget = sqlite3.connect(tmp_path / "request_budget.db")
    budget.execute("UPDATE request_log SET ts = ts - 3700 WHERE kind = 'discord_palestine'")      # the sent messages are now more than an hour old
    budget.commit()
    budget.close()
    out = palestine_notify.renotify_pending(conn, data_dir=tmp_path)
    assert out == [(cap + 1, "sent"), (cap + 2, "sent"), (cap + 3, "sent")] and len(SENT) == cap + 3      # the next window sends all of them, in order
    assert all("suppressed_before" not in m for m in SENT) and palestine_notify.pending_ids(conn) == []
    assert palestine_notify.renotify_pending(conn, data_dir=tmp_path) == []      # once only


def test_the_daily_cap_also_makes_the_push_wait(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DISCORD_PALESTINE_MAX_PER_HOUR", 100)
    monkeypatch.setattr(config, "DISCORD_PALESTINE_MAX_PER_DAY", 2)
    for i in range(1, 5):
        palestine_pipeline.raise_alert(conn, leak(conn, i), 9, data_dir=tmp_path)
    assert len(SENT) == 2 and palestine_notify.pending_ids(conn) == [3, 4]
    import sqlite3
    budget = sqlite3.connect(tmp_path / "request_budget.db")
    budget.execute("UPDATE request_log SET ts = ts - 3700 WHERE kind = 'discord_palestine'")      # an hour later the daily limit still holds
    budget.commit()
    budget.close()
    assert palestine_notify.renotify_pending(conn, data_dir=tmp_path) == [(3, "deferred_cap")] and len(SENT) == 2


def test_other_alert_types_keep_their_behaviour_no_pending_state_is_created_for_them(conn, tmp_path):
    from core import discord_notify
    sent = []
    assert discord_notify.send_alert_status("x", sender=lambda url, text: sent.append(text) or 204, webhook_url="https://discord.example/w") == (True, "HTTP 204") and sent == ["x"]
    assert palestine_notify.pending_ids(conn) == []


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


# ---------------------------------------------------------------- audit D-110: failed sends are retried, order is kept, a locked budget cannot cause a second send
def test_a_failed_first_send_is_queued_and_retried_by_a_later_cycle(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda m: False)                 # Discord is down
    palestine_pipeline.raise_alert(conn, leak(conn, 1), 9, data_dir=tmp_path)
    assert palestine_notify.pending_ids(conn) == [1]
    assert palestine_notify.renotify_pending(conn, data_dir=tmp_path) == [(1, "failed")] and palestine_notify.pending_ids(conn) == [1]     # still down: waits
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda m: SENT.append(m) or True)
    assert palestine_notify.renotify_pending(conn, data_dir=tmp_path) == [(1, "sent")] and len(SENT) == 1
    assert conn.execute("SELECT value FROM checkpoints WHERE key = 'discord_pending:1'").fetchone()[0] == "done:sent"


def test_a_new_critical_leak_does_not_jump_ahead_of_older_waiting_pushes(conn, tmp_path, monkeypatch):
    cap = config.DISCORD_PALESTINE_MAX_PER_HOUR
    for i in range(1, cap + 2):
        palestine_pipeline.raise_alert(conn, leak(conn, i), 9, data_dir=tmp_path)           # leak cap+1 waits
    assert palestine_notify.pending_ids(conn) == [cap + 1]
    import sqlite3
    budget = sqlite3.connect(tmp_path / "request_budget.db")
    budget.execute("UPDATE request_log SET ts = ts - 3700 WHERE kind = 'discord_palestine'")      # the window has room again
    budget.commit()
    budget.close()
    SENT.clear()
    palestine_pipeline.raise_alert(conn, leak(conn, cap + 2), 9, data_dir=tmp_path)         # a NEWER critical leak arrives first: the older waiting one goes out before it
    assert [m for m in SENT if f"leak={cap + 1} " in m + " "] and "leak=%d" % (cap + 1) in SENT[0] and "leak=%d" % (cap + 2) in SENT[1]
    assert palestine_notify.pending_ids(conn) == []


def test_a_locked_budget_database_after_the_send_never_causes_a_second_send(conn, tmp_path, monkeypatch):
    from core import request_budget
    monkeypatch.setattr(request_budget, "charge", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("database is locked")))
    palestine_pipeline.raise_alert(conn, leak(conn, 1), 9, data_dir=tmp_path)
    palestine_pipeline.raise_alert(conn, leak(conn, 1), 9, data_dir=tmp_path)
    assert len(SENT) == 1 and conn.execute("SELECT value FROM checkpoints WHERE key = 'discord_palestine:1'").fetchone()[0] == "sent"
