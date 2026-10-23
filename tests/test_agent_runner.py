"""Step 5 (P11.1-P11.6): the agents run only as tools/worker.py subprocesses; offline smoke on synthetic rows; alerts; consumer rules."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest
from PIL import Image

from core import agent_db, agent_results, agent_runner, block_detector, config, db, site_guard


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "darkwatch.db"
    db.init_db(path)
    c = db.connect(path)
    c.row_factory = __import__("sqlite3").Row
    yield c
    c.close()


def test_the_runner_never_imports_or_copies_agent_code():
    import pathlib
    text = (pathlib.Path(config.ROOT) / "core" / "agent_runner.py").read_text()
    assert "import image_agent" not in text and "import link_agent" not in text and "shutil" not in text
    assert not (pathlib.Path(config.ROOT) / "image_agent").exists() and not (pathlib.Path(config.ROOT) / "link_agent").exists()


def test_worker_environment_is_a_whitelist_without_keys_and_vision_is_off_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("DARKWATCH_URLSCAN_API_KEY", "secret-should-not-pass")
    monkeypatch.setenv("NVIDIA_API_KEY", "secret2")
    monkeypatch.setenv("SITE_PASSWORD", "secret3")
    env = agent_runner.worker_env(tmp_path)
    assert env["DARKWATCH_EXTERNAL_VISION"] == "0" and env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["DARKWATCH_MODEL_HEALTH_DB"] == str(tmp_path / "agents_model_health.db")
    assert not any("secret" in v for v in env.values()) and "SITE_PASSWORD" not in env and "DARKWATCH_URLSCAN_API_KEY" not in env
    assert "DARKWATCH_URLSCAN_API_KEY" in agent_runner.worker_env(tmp_path, allow_tier2=True)
    assert agent_runner.worker_env(tmp_path, external_vision=True)["DARKWATCH_EXTERNAL_VISION"] == "0"  # gate closed -> still off
    site_guard.write_signed_flag(tmp_path, "PILOT_GATE_OPEN.flag")
    assert agent_runner.worker_env(tmp_path, external_vision=True)["DARKWATCH_EXTERNAL_VISION"] == "1"


def test_offline_smoke_tiny_image_onion_link_and_metadata_ip(conn, tmp_path):
    """P11.6: tiny image -> generic / skipped_tiny; onion link -> unknown + manual review; 169.254.169.254 -> quarantine_rejected."""
    tiny = tmp_path / "tiny.png"
    Image.new("RGB", (4, 4), "white").save(tiny)
    site = conn.execute("INSERT INTO sites (name, base_url) VALUES ('x','y')").lastrowid        # a loopback (mock / synthetic) leak: provably not real
    conn.execute("INSERT INTO leaks (id, site_id, external_id, raw_url, hidden_content_status, images_json) VALUES (1, ?, 't-1', 'http://127.0.0.1:8765/Thread-Synthetic-1', 'pending', '[]')", (site,))
    conn.commit()
    agent_db.enqueue_image(conn, "1", "visible", str(tiny))
    agent_db.enqueue_link(conn, "1", "visible", "http://abcdefghijklmnopqrstuvwxyz234567abcdefghijklmnopqrstuvwx.onion/x")
    agent_db.enqueue_link(conn, "1", "visible", "http://169.254.169.254/latest/meta-data/")
    db_path = str(tmp_path / "darkwatch.db")
    img = agent_runner.run_worker("image", db_path, data_dir=tmp_path, timeout=300)
    lnk = agent_runner.run_worker("link", db_path, data_dir=tmp_path, timeout=300)
    assert img.exit_code == 0 and lnk.exit_code == 0 and img.summary["type"] == "summary" and lnk.summary["type"] == "summary"
    image = conn.execute("SELECT * FROM leak_images").fetchone()
    assert image["classification"] == "generic" and image["analysis_path"] == "skipped_tiny"
    links = {r["url"][:20]: r for r in conn.execute("SELECT * FROM leak_links")}
    onion = next(r for k, r in links.items() if "onion" in r["url"])
    meta = next(r for r in links.values() if "169.254" in r["url"])
    assert onion["final_verdict"] == "unknown" and onion["needs_manual_review"] == 1
    assert "quarantine" in (meta["reason"] or "") or meta["quarantine_ok"] == 0
    assert [r["url"] for r in agent_results.manual_review_links(conn)] == [onion["url"]]
    assert agent_runner.handle_result(conn, img) == [] and agent_runner.handle_result(conn, lnk) == []
    assert not (tmp_path / "__pycache__").exists()


def test_nothing_is_written_inside_the_agents_folder(conn, tmp_path):
    from core import db as dbm
    root = dbm._agents_dir()
    before = sorted(str(p) for p in root.rglob("*") if p.is_file())
    agent_runner.run_worker("link", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, timeout=300)
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, timeout=300)
    assert sorted(str(p) for p in root.rglob("*") if p.is_file()) == before


class R:
    def __init__(self, code, summary=None, err=""):
        self.agent, self.exit_code, self.summary, self.stderr_tail, self.items = "image", code, summary or {}, err, []


def test_worker_trouble_becomes_alerts(conn):
    assert agent_runner.handle_result(conn, R(1, {"type": "summary"}, "boom")) == ["agent_worker_exit"]
    assert agent_runner.handle_result(conn, R(3)) == ["agent_worker_exit"]
    assert agent_runner.handle_result(conn, R(0, {"write_errors": 2, "parked": 1})) == ["agent_write_errors", "agent_parked_rows"]
    sev = lambda prefix: {r[0] for r in conn.execute("SELECT severity FROM alerts WHERE message LIKE ?", (prefix + "%",))}  # noqa: E731
    assert sev("agent_worker_exit") == {"critical"} and sev("agent_write_errors") == {"critical"} and sev("agent_parked_rows") == {"normal"}
    with pytest.raises(agent_runner.AgentRunnerError):
        agent_runner.handle_result(conn, R(2, err="bad args"))  # exit 2 = our bug, never hidden


def test_a_stop_flag_prevents_starting_a_worker(conn, tmp_path):
    (tmp_path / "BLOCKED.flag").write_text("x")
    with pytest.raises(block_detector.BlockedError):
        agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path)


def test_a_loop_worker_is_stopped_with_sigterm_not_sigkill(conn, tmp_path):
    proc = agent_runner.start_loop("link", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, sleep=1)
    time.sleep(2)
    assert proc.poll() is None
    code = agent_runner.stop_loop(proc, grace=30)
    assert code == 0  # exit 0 after SIGTERM (a SIGKILL would give -9)


def test_consumer_rules(conn):
    def row(**kw):
        base = {"status": "success", "classification": "generic", "degraded": 0, "retryable": 0, "reason": None, "flagged_numbers": None}
        base.update(kw)
        return base
    assert agent_results.image_is_final(row())
    assert not agent_results.image_is_final(row(degraded=1)) and not agent_results.image_is_final(row(retryable=1))
    assert not agent_results.image_is_final(row(reason="ocr_truncated")) and not agent_results.image_is_final(row(status=None))
    assert agent_results.image_is_final(row(classification="data_sample", degraded=1))
    assert not agent_results.image_numbers_verified(row(flagged_numbers='["123"]')) and agent_results.image_numbers_verified(row())

    def link(**kw):
        base = {"final_verdict": "benign", "tier2_status": "complete", "needs_manual_review": 0, "urlscan_verdict": "benign",
                "hybrid_analysis_verdict": "benign", "submitted_redactions": "[]"}
        base.update(kw)
        return base
    assert agent_results.link_is_safe(link())
    for bad in ({"final_verdict": "unknown"}, {"tier2_status": "partial"}, {"needs_manual_review": 1}, {"urlscan_verdict": None},
                {"hybrid_analysis_verdict": None}, {"submitted_redactions": '["token"]'}, {"final_verdict": None}):
        assert not agent_results.link_is_safe(link(**bad)), bad


def test_cli_runs_both_workers_and_prints_summaries(conn, tmp_path):
    r = subprocess.run([sys.executable, "tools/run_agents.py", "--db", str(tmp_path / "darkwatch.db"), "--agent", "both", "--once"], cwd=config.ROOT,
                       capture_output=True, text=True, timeout=300, env=dict(os.environ))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = [x for x in (json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")) if "agent" in x]
    assert [x["agent"] for x in lines] == ["image", "link"] and all(x["exit"] == 0 for x in lines)


def _leak_with_image(conn, tmp_path, url):
    from PIL import Image
    png = tmp_path / "x.png"
    Image.new("RGB", (4, 4), "white").save(png)
    site = conn.execute("INSERT INTO sites (name, base_url) VALUES ('x','y')").lastrowid if not conn.execute("SELECT 1 FROM sites").fetchone() else 1
    lid = conn.execute("INSERT INTO leaks (site_id, external_id, raw_url, hidden_content_status, images_json) VALUES (?, 't-9', ?, 'pending', '[]')", (site, url)).lastrowid
    conn.commit()
    agent_db.enqueue_image(conn, str(lid), "visible", str(png))


def test_images_of_real_leaks_are_never_sent_to_the_image_worker_while_the_gate_is_closed(conn, tmp_path, monkeypatch):
    _leak_with_image(conn, tmp_path, "https://forum.example/Thread-9")
    started = []
    fake = lambda cmd, **k: started.append(cmd) or __import__("types").SimpleNamespace(stdout="", stderr="", returncode=0)  # noqa: E731
    with pytest.raises(agent_runner.RealImagesRefused):
        agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    with pytest.raises(agent_runner.AgentRunnerError):        # the image worker never runs as a loop (audit H1 of Phase I)
        agent_runner.start_loop("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path)
    assert not started
    agent_runner.run_worker("link", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)  # links do not need the image rule
    agent_runner.stats("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)  # read-only stats are fine
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    monkeypatch.setenv("DARKWATCH_VISION_ALLOW", "m1")
    monkeypatch.setattr(agent_runner, "vision_policy_installed", lambda: True)
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    assert len(started) == 3


def test_synthetic_mock_images_still_run_with_the_gate_closed(conn, tmp_path):
    _leak_with_image(conn, tmp_path, "http://127.0.0.1:8765/Thread-Synthetic-9")
    assert agent_runner.real_images_pending(str(tmp_path / "darkwatch.db")) == 0
    r = agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, timeout=300)
    assert r.exit_code == 0 and r.summary["written"] == 1


def test_every_module_the_image_agent_imports_at_runtime_exists_in_the_project_venv():
    """Found by tools/image_agent_e2e.py: numpy was missing, so local OCR failed (local_ocr_failed:internal_error:ModuleNotFoundError) on every
    non-tiny image while the tiny-image smoke test still passed. Keep the light dependency set honest."""
    import importlib
    for name in ("PIL", "pytesseract", "magic", "rapidfuzz", "numpy", "requests", "idna"):
        importlib.import_module(name)
    import re
    text = (config.ROOT / "requirements.txt").read_text().lower()
    for pkg in ("pillow", "pytesseract", "python-magic", "rapidfuzz", "numpy", "requests"):
        assert re.search(rf"^{pkg}==", text, re.M), pkg


def test_real_images_run_only_in_strict_mode_with_the_allow_lists_and_only_when_the_agent_carries_the_patch(conn, tmp_path, monkeypatch):
    _leak_with_image(conn, tmp_path, "https://forum.example/Thread-9")
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    envs = []
    fake = lambda cmd, **k: envs.append(k["env"]) or __import__("types").SimpleNamespace(stdout="", stderr="", returncode=0)  # noqa: E731
    monkeypatch.setenv("DARKWATCH_VISION_ALLOW", "none")
    monkeypatch.setattr(agent_runner, "local_only_installed", lambda: False)
    with pytest.raises(agent_runner.RealImagesRefused, match="EMPTY"):  # an explicit empty list and no local-only mode in the agent: refused
        agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    monkeypatch.setattr(agent_runner, "local_only_installed", lambda: True)
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)       # empty list + patch 3: LOCAL-ONLY run
    assert envs and envs[-1]["DARKWATCH_VISION_LOCAL_ONLY"] == "1" and envs[-1]["DARKWATCH_EXTERNAL_VISION"] == "0" and "DARKWATCH_VISION_ALLOW" not in envs[-1]
    envs.clear()
    monkeypatch.setenv("DARKWATCH_VISION_ALLOW", "claude-sonnet-5,claude-opus-5.5")  # a test value, not a decision
    monkeypatch.setattr(agent_runner, "vision_policy_installed", lambda: False)
    with pytest.raises(agent_runner.RealImagesRefused, match="patch"):
        agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    monkeypatch.setattr(agent_runner, "vision_policy_installed", lambda: True)
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    env = envs[0]
    assert env["DARKWATCH_VISION_STRICT"] == "1" and env["DARKWATCH_VISION_ALLOW"] == "claude-sonnet-5,claude-opus-5.5"
    assert env["DARKWATCH_PRIMARY_VISION_CHAIN"] == env["DARKWATCH_VISION_ALLOW"] and "gemini" not in env["DARKWATCH_VISION_ALLOW"]
    assert env["DARKWATCH_PRIMARY_BASE_URL"] == config.VISION_PROXY_URL == "http://127.0.0.1:8082/v1"
    assert env["DARKWATCH_TEXT_CHAIN"] == env["DARKWATCH_TEXT_ALLOW"] == ",".join(config.llm_sensitive_allowlist())
    assert env["DARKWATCH_EXTERNAL_VISION"] == "0"            # nothing leaves unless the caller explicitly asks AND the gate is open
    assert agent_runner.worker_env(tmp_path)["DARKWATCH_EXTERNAL_VISION"] == "0" and "DARKWATCH_VISION_STRICT" not in agent_runner.worker_env(tmp_path)


def test_vision_policy_detection_reads_the_source_text_only(tmp_path, monkeypatch):
    fake_agents = tmp_path / "agents" / "image_agent"
    fake_agents.mkdir(parents=True)
    (fake_agents / "agent.py").write_text("x = 1\n")
    monkeypatch.setenv("DARKWATCH_AGENTS_DIR", str(tmp_path / "agents"))
    assert agent_runner.vision_policy_installed() is False
    (fake_agents / "agent.py").write_text('os.environ.get("DARKWATCH_VISION_STRICT")\n')
    assert agent_runner.vision_policy_installed() is False        # all three patched files are needed (a partial patch is not enough)
    (fake_agents / "core").mkdir()
    (fake_agents / "core" / "llm_client.py").write_text("DARKWATCH_VISION_ALLOW")
    (fake_agents / "core" / "vision_steps.py").write_text("parse_read_confidence")
    assert agent_runner.vision_policy_installed() is True


def test_vision_proxy_url_chain_and_allowlist_are_configurable_default_is_the_d060_list(monkeypatch):
    monkeypatch.delenv("DARKWATCH_VISION_ALLOW", raising=False)
    monkeypatch.delenv("DARKWATCH_VISION_ASK", raising=False)
    assert config.vision_allowlist() == ("MiMo-V2.6-Pro", "GLM-5.3-Flash", "Kimi-K2.6") == config.vision_chain()    # D-060
    monkeypatch.setenv("DARKWATCH_VISION_ALLOW", "none")
    assert config.vision_allowlist() == () and config.vision_chain() == ()                                          # explicit empty list
    monkeypatch.setenv("DARKWATCH_VISION_ALLOW", "Model-A, Model-B")
    assert config.vision_allowlist() == ("Model-A", "Model-B") and config.vision_chain() == ("Model-A", "Model-B")
    monkeypatch.setenv("DARKWATCH_VISION_ASK", "ask-1,ask-2")
    assert config.vision_chain() == () and config.vision_allowlist() == ("Model-A", "Model-B")      # a chain outside the allow-list is dropped (audit M1)
    monkeypatch.setenv("DARKWATCH_VISION_ASK", "Model-B,ask-1")
    assert config.vision_chain() == ("Model-B",)


@pytest.mark.parametrize("args", [(), ("--batch", "5"), ("--workers", "2"), ("--once",), ("--loop",)])
def test_audit_H1_every_way_to_start_the_image_worker_is_guarded(conn, tmp_path, args):
    _leak_with_image(conn, tmp_path, "https://forum.example/Thread-9")
    fake = lambda cmd, **k: pytest.fail("worker started")  # noqa: E731
    with pytest.raises(agent_runner.RealImagesRefused):
        agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), args=args, data_dir=tmp_path, runner=fake)


@pytest.mark.parametrize("case", ["orphan", "non_numeric", "null_url", "in_progress", "unicode_digit"])
def test_audit_H1_images_not_provably_loopback_count_as_real(conn, tmp_path, case):
    from PIL import Image
    png = tmp_path / "y.png"
    Image.new("RGB", (4, 4), "white").save(png)
    site = conn.execute("INSERT INTO sites (name, base_url) VALUES ('x','y')").lastrowid
    if case == "null_url":
        lid = conn.execute("INSERT INTO leaks (site_id, external_id, raw_url, hidden_content_status, images_json) VALUES (?, 't-1', NULL, 'pending', '[]')", (site,)).lastrowid
        leak_ref, status = str(lid), None
    else:
        leak_ref, status = {"orphan": "4242", "non_numeric": "abc", "in_progress": None, "unicode_digit": "\u00b2"}[case] or "1", None
        if case == "in_progress":
            lid = conn.execute("INSERT INTO leaks (site_id, external_id, raw_url, hidden_content_status, images_json) VALUES (?, 't-2', 'https://forum.example/T', 'pending', '[]')", (site,)).lastrowid
            leak_ref, status = str(lid), "in_progress"
    conn.execute("INSERT INTO leak_images (leak_id, found_in, image_path, discovered_at, status) VALUES (?, 'visible', ?, 1.0, ?)", (leak_ref, str(png), status))
    conn.commit()
    assert agent_runner.real_images_pending(str(tmp_path / "darkwatch.db")) == 1


def test_audit_H1_a_database_error_counts_as_real_and_stats_and_requeue_stay_allowed(conn, tmp_path):
    (tmp_path / "broken.db").write_bytes(b"not a database" * 50)
    assert agent_runner.real_images_pending(str(tmp_path / "broken.db")) == 1
    assert agent_runner.real_images_pending(str(tmp_path / "missing.db")) == 0
    _leak_with_image(conn, tmp_path, "https://forum.example/Thread-9")
    ran = []
    fake = lambda cmd, **k: ran.append(cmd) or __import__("types").SimpleNamespace(stdout="", stderr="", returncode=0)  # noqa: E731
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), args=("--stats",), data_dir=tmp_path, runner=fake)
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), args=("--requeue-retryable", "--max-attempts", "3"), data_dir=tmp_path, runner=fake)
    assert len(ran) == 2


def test_audit_M4_the_vision_proxy_must_be_loopback_and_never_8080_or_8081(conn, tmp_path, monkeypatch):
    _leak_with_image(conn, tmp_path, "https://forum.example/Thread-9")
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    monkeypatch.setenv("DARKWATCH_VISION_ALLOW", "m1")
    monkeypatch.setattr(agent_runner, "vision_policy_installed", lambda: True)
    fake = lambda cmd, **k: __import__("types").SimpleNamespace(stdout="", stderr="", returncode=0)  # noqa: E731
    for bad in ("https://api.external.example/v1", "http://127.0.0.1:8080/v1", "http://127.0.0.1:8081/v1"):
        monkeypatch.setattr(config, "VISION_PROXY_URL", bad)
        with pytest.raises(agent_runner.RealImagesRefused, match="proxy"):
            agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    monkeypatch.setattr(config, "VISION_PROXY_URL", "http://127.0.0.1:8082/v1")
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)


def test_audit_LOW_a_partial_patch_is_not_accepted(tmp_path, monkeypatch):
    root = tmp_path / "agents" / "image_agent" / "core"
    root.mkdir(parents=True)
    (tmp_path / "agents" / "image_agent" / "agent.py").write_text("DARKWATCH_VISION_STRICT")
    (root / "llm_client.py").write_text("nothing")
    (root / "vision_steps.py").write_text("nothing")
    monkeypatch.setenv("DARKWATCH_AGENTS_DIR", str(tmp_path / "agents"))
    assert agent_runner.vision_policy_installed() is False
    (root / "llm_client.py").write_text("DARKWATCH_VISION_ALLOW")
    (root / "vision_steps.py").write_text("def parse_read_confidence")
    assert agent_runner.vision_policy_installed() is True


def test_a_leak_id_that_is_a_synthetic_leaks_external_id_is_not_real_but_an_unknown_one_is(conn, tmp_path):
    from PIL import Image
    png = tmp_path / "z.png"
    Image.new("RGB", (4, 4), "white").save(png)
    site = conn.execute("INSERT INTO sites (name, base_url) VALUES ('x','y')").lastrowid
    conn.execute("INSERT INTO leaks (site_id, external_id, raw_url, hidden_content_status, images_json) VALUES (?, 'ACC1', 'http://127.0.0.1:8765/T', 'pending', '[]')", (site,))
    conn.execute("INSERT INTO leak_images (leak_id, found_in, image_path, discovered_at) VALUES ('ACC1', 'visible', ?, 1.0)", (str(png),))
    conn.commit()
    assert agent_runner.real_images_pending(str(tmp_path / "darkwatch.db")) == 0
    conn.execute("INSERT INTO leak_images (leak_id, found_in, image_path, discovered_at) VALUES ('NOPE', 'visible', ?, 1.0)", (str(png),))
    conn.commit()
    assert agent_runner.real_images_pending(str(tmp_path / "darkwatch.db")) == 1


def test_link_wrapper_prefixes_only_the_link_worker_command(conn, tmp_path, monkeypatch):
    seen = {}
    fake = lambda cmd, **k: seen.setdefault(len(seen), cmd) and __import__("types").SimpleNamespace(stdout="", stderr="", returncode=0)  # noqa: E731
    monkeypatch.setenv("DARKWATCH_LINK_WRAPPER", "unshare -rn")
    agent_runner.run_worker("link", str(tmp_path / "d.db"), data_dir=tmp_path, runner=fake)
    agent_runner.stats("image", str(tmp_path / "d.db"), data_dir=tmp_path, runner=fake)
    assert seen[0][:2] == ["unshare", "-rn"] and "python" in seen[0][2] and "tools/worker.py" in seen[0]
    assert seen[1][0] != "unshare"


def test_discord_dryrun_sends_nothing_and_does_not_read_dotenv(tmp_path, monkeypatch):
    from core import discord_notify
    f = tmp_path / "d.txt"
    monkeypatch.setenv("DARKWATCH_DISCORD_MODE", "dryrun")
    monkeypatch.setenv("DARKWATCH_DISCORD_DRYRUN_FILE", str(f))
    monkeypatch.setattr(discord_notify.requests, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    monkeypatch.setattr(discord_notify, "load_dotenv", lambda *a, **k: (_ for _ in ()).throw(AssertionError(".env read")))
    assert discord_notify.send_alert_status("hello") == (True, "dry-run") and f.read_text().strip() == "hello"


# ---- D-066: requeue spacing and "no attempt spent when no model call can be made" --------------------------------------------
def test_image_requeue_is_spaced_by_more_than_the_longest_cooldown(tmp_path, monkeypatch):
    from core.model_health import RATE_LIMIT_STEPS
    assert config.IMAGE_REQUEUE_MIN_SPACING_S >= 200 > max(RATE_LIMIT_STEPS)
    monkeypatch.delenv("DARKWATCH_REQUEUE_SPACING_S", raising=False)
    ran = []
    fake = lambda cmd, **k: ran.append(cmd) or __import__("types").SimpleNamespace(stdout="", stderr="", returncode=0)  # noqa: E731
    r1 = agent_runner.requeue_retryable("image", str(tmp_path / "d.db"), data_dir=tmp_path, runner=fake)
    r2 = agent_runner.requeue_retryable("image", str(tmp_path / "d.db"), data_dir=tmp_path, runner=fake)
    assert len(ran) == 1 and r2.summary["skipped"] == "spacing" and 190 < r2.summary["wait_s"] <= 200 and r1.summary.get("skipped") is None
    agent_runner.requeue_retryable("link", str(tmp_path / "d.db"), data_dir=tmp_path, runner=fake)       # the link queue is not spaced
    assert len(ran) == 2
    import json
    state = tmp_path / "requeue_state.json"
    state.write_text(json.dumps({"image_last_requeue": __import__("time").time() - 201}))
    agent_runner.requeue_retryable("image", str(tmp_path / "d.db"), data_dir=tmp_path, runner=fake)
    assert len(ran) == 3                                                                             # after 200 s it runs again


def _health_db(path, rows):
    import sqlite3
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE model_health (model TEXT PRIMARY KEY, consecutive_failures INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'healthy', cooldown_until REAL NOT NULL DEFAULT 0)")
    c.executemany("INSERT INTO model_health VALUES (?,?,?,?)", rows)
    c.commit()
    c.close()


def test_no_worker_run_and_no_attempt_when_every_vision_model_is_cooling(conn, tmp_path, monkeypatch):
    import time
    from core import site_guard
    _leak_with_image(conn, tmp_path, "https://forum.example/Thread-9")
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    monkeypatch.setattr(agent_runner, "vision_policy_installed", lambda: True)
    names = config.vision_allowlist()
    _health_db(tmp_path / "agents_model_health.db", [(n, 3, "unhealthy", time.time() + 120) for n in names])
    ran = []
    fake = lambda cmd, **k: ran.append(cmd) or __import__("types").SimpleNamespace(stdout="", stderr="", returncode=0)  # noqa: E731
    res = agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    assert ran == [] and res.summary["skipped"] == "all_vision_models_cooling" and res.exit_code == 0
    assert conn.execute("SELECT COALESCE(MAX(attempts),0) FROM leak_images").fetchone()[0] == 0          # nothing was claimed: no attempt was spent
    _health_db(tmp_path / "h2.db", [])
    import sqlite3
    c = sqlite3.connect(tmp_path / "agents_model_health.db")
    c.execute("UPDATE model_health SET status = 'healthy' WHERE model = ?", (names[2],))
    c.commit()
    c.close()
    agent_runner.run_worker("image", str(tmp_path / "darkwatch.db"), data_dir=tmp_path, runner=fake)
    assert len(ran) == 1                                                                              # one model available -> the worker runs
    assert agent_runner.vision_models_all_cooling(tmp_path, now=time.time() + 1000) is False          # cooldowns over -> run


def test_the_download_caps_still_hold_with_the_new_rules(conn, tmp_path):
    from core import image_fetch
    for leak in range(1, 6):
        image_fetch.enqueue_images(conn, leak, f"https://forum.example/Thread-{leak}", [f"https://forum.example/{leak}/{n}.png" for n in range(4)], data_dir=tmp_path,
                                   fetcher=lambda u: (b"\x89PNG" + u.encode(), ".png"))
    per_leak = [r[0] for r in conn.execute("SELECT COUNT(*) FROM leak_images GROUP BY leak_id")]
    assert max(per_leak) <= 3 and conn.execute("SELECT COUNT(*) FROM leak_images").fetchone()[0] <= 9
