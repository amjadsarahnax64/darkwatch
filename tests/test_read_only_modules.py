"""D-068: the read-only layers (scraper, backfill, monitor, image fetch, page scripts) can NEVER send POST/PUT/PATCH/DELETE to the real forum - not by convention, by the guard itself, even with the pilot gate open.
Behavioural tests (not a text grep) + a structural scan of which modules can issue write requests at all."""
import ast
import json
from pathlib import Path

import pytest

from core import fetch, site_guard

ROOT = Path(__file__).resolve().parent.parent
REAL = "https://forum.example.invalid/Thread-1"


@pytest.fixture
def open_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example.invalid")
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    return tmp_path


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "post"])
def test_with_the_gate_open_a_write_to_the_real_forum_is_refused_unless_login_or_reply(open_gate, method):
    site_guard.check_url_allowed(REAL, "GET", data_dir=open_gate)
    site_guard.check_url_allowed(REAL, "HEAD", data_dir=open_gate)
    with pytest.raises(site_guard.RealSiteRefused, match="read-only"):
        site_guard.check_url_allowed(REAL, method, data_dir=open_gate)
    site_guard.check_url_allowed(REAL, method, data_dir=open_gate, write_ok=True)               # the reply layer
    site_guard.check_url_allowed(REAL, method, data_dir=open_gate, allow_login_post=True)       # the login


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_fetch_page_of_kind_read_cannot_write_to_the_real_forum_and_nothing_is_ledgered(open_gate, method):
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(REAL, kind="read", method=method, data_dir=open_gate, pace=False)
    assert not (open_gate / site_guard.LEDGER_NAME).exists()                                 # refused before anything left


def test_the_route_guard_blocks_a_page_script_that_posts_to_the_real_forum(open_gate):
    class Req:
        def __init__(self, url, method):
            self.url, self.method, self.resource_type = url, method, "xhr"

        def is_navigation_request(self):
            return False

    class Route:
        def __init__(self, req):
            self.request, self.aborted, self.fetched = req, False, False

        def abort(self):
            self.aborted = True

        def fetch(self, **kw):
            self.fetched = True
            raise AssertionError("must not be fetched")

    class Ctx:
        handler = None

        def route(self, pattern, handler):
            Ctx.handler = handler

    class Session:
        violations, size_errors = [], []
        context = Ctx()
    fetch._install_route_guard(Session, open_gate, False, False)
    r = Route(Req(REAL, "POST"))
    Ctx.handler(r)
    assert r.aborted and not r.fetched and not (open_gate / site_guard.LEDGER_NAME).exists()


READ_ONLY_NAMES = ("scrap", "crawl", "backfill", "monitor", "parse")
# modules that are ALLOWED to issue write-capable HTTP calls, each for a stated reason (anything else fails the structural scan below)
WRITE_CAPABLE = {
    "core/fetch.py": "the single guarded fetch path (GET navigation, POST through the guard: login / reply only)",
    "core/llm_client.py": "POST to the LOCAL text proxy (loopback, ledgered)",
    "core/model_relay.py": "POST forwarded to the LOCAL model proxies (loopback, ledgered)",
    "core/discord_notify.py": "POST of an alert to the owner's Discord webhook",
    "tools/probe_vision_models.py": "POST to the local vision proxy (ledgered)",
    "tools/text_model_probe.py": "uses llm_client (no direct write call)",
    "tools/agents_full_e2e.py": "harness relay to the local proxies (ledgered)",
    "tools/pilot_workflow_e2e.py": "harness relay + mock site control (loopback only)",
    "tools/link_sandbox.py": "fake provider servers inside a namespace",
}
WRITE_CALLS = {"post", "put", "patch", "delete", "fill", "press_sequentially", "set_input_files"}


def _write_calls(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in WRITE_CALLS:
            out.append((node.lineno, node.func.attr))
    return out


def test_no_scraper_backfill_or_monitor_module_contains_a_write_call_or_a_method_literal():
    offenders = []
    for folder in ("core", "adapters", "tools"):
        for p in (ROOT / folder).rglob("*.py"):
            name = p.name.lower()
            if not any(k in name for k in READ_ONLY_NAMES) or any(k in name for k in ("login", "auth", "reply", "session")):
                continue
            offenders += [(str(p.relative_to(ROOT)), ln, a) for ln, a in _write_calls(p)]
            for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and node.value in ("POST", "PUT", "PATCH", "DELETE"):
                    offenders.append((str(p.relative_to(ROOT)), node.lineno, repr(node.value)))
    assert offenders == [], offenders


def test_only_the_known_modules_can_issue_write_requests_at_all():
    found = {}
    for folder in ("core", "adapters", "tools"):
        for p in (ROOT / folder).rglob("*.py"):
            calls = _write_calls(p)
            if calls:
                found[str(p.relative_to(ROOT))] = calls
    known_writers = set(WRITE_CAPABLE) | {"adapters/darkforums/auth.py", "adapters/darkforums/reply.py", "tools/capture_samples.py", "tools/login_manual.py", "tools/run_replies.py",
                                           "tools/image_agent_e2e2.py", "tools/image_agent_e2e3.py", "tools/vision_refusal_test.py", "tools/make_demo_db.py", "tools/test_models.py",
                                           "tools/compare_models.py", "tools/send_test_alert.py", "tools/test_discord.py"}
    unknown = sorted(set(found) - known_writers)
    assert unknown == [], f"new module with a write-capable call: {unknown} (add it to the list only after checking it cannot reach the real forum)"


def test_the_historical_contacts_are_data_not_code():
    data = json.loads((ROOT / "config" / "phase6_historical_contacts.json").read_text())
    assert len(data["contacts"]) == 6 and sum(c["method"] == "POST" for c in data["contacts"]) == 1
    assert "POST" not in (ROOT / "tools" / "backfill_real_site_ledger.py").read_text().split('"""', 2)[2]
