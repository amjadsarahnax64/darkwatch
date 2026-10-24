"""D-072 / D-073: the real-site ledger records the resource TYPE; documents and sub-resources are counted apart; image / media / font requests are
aborted before anything is logged or sent; a sub-resource tripwire (per document, per hour) aborts the rest. No network: a fake route object."""
import json

import pytest

from core import config, fetch, request_budget, site_guard

FORUM = "forum.example.invalid"


class Resp:
    status, headers = 200, {}
    def body(self): return b"x"


class Req:
    def __init__(self, url, rtype="document", nav=None, main=True, method="GET"):
        self.url, self.method, self.resource_type, self.headers = url, method, rtype, {}
        self._nav = (rtype == "document") if nav is None else nav
        self.frame = type("F", (), {"parent_frame": None if main else object()})()
    def is_navigation_request(self): return self._nav


class Route:
    def __init__(self, url, rtype="document", **kw):
        self.request, self.log = Req(url, rtype, **kw), []
    def fetch(self, max_redirects=0, headers=None, timeout=None):
        self.log.append("fetch")
        return Resp()
    def fulfill(self, response=None): self.log.append("fulfill")
    def abort(self): self.log.append("abort")


@pytest.fixture
def gate(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: FORUM)
    site_guard.write_signed_flag(tmp_path, site_guard.GATE_FLAG)
    return tmp_path


def handler(data_dir):
    holder = {}
    session = type("S", (), {"violations": [], "size_errors": [], "context": type("C", (), {"route": lambda s, pattern, h: holder.update(h=h)})()})()
    fetch._install_route_guard(session, data_dir, False, False)
    return holder["h"]


def lines(data_dir):
    return [json.loads(x) for x in site_guard.ledger_path(data_dir).read_text().splitlines()]


# ---- F4: image / media / font are aborted before anything is logged or sent
@pytest.mark.parametrize("rtype", ["image", "media", "font", "ping", "websocket", "eventsource", "manifest", "texttrack"])
def test_blocked_types_are_aborted_before_any_check_log_or_send(gate, rtype):
    h = handler(gate)
    route = Route(f"https://{FORUM}/static/a.png?token=secret", rtype)
    h(route)
    assert route.log == ["abort"]                                           # never fetched, never fulfilled
    assert not site_guard.ledger_path(gate).exists()                        # nothing logged
    assert request_budget.count_real(gate)[0] == 0                          # nothing counted
    assert request_budget.total_used(gate, "subresource_aborted") == 0      # not even the tripwire counters: this is a different, earlier rule


# ---- F1: the type is recorded (and only the type)
def test_ledger_and_budget_db_record_the_resource_type_without_url_or_query(gate):
    h = handler(gate)
    for rtype, main in (("document", True), ("stylesheet", True), ("script", True), ("xhr", True), ("document", False)):
        route = Route(f"https://{FORUM}/Thread-1?secret=1#frag", rtype, main=main)
        h(route)
        assert route.log == ["fetch", "fulfill"]
    rows = [r for r in lines(gate) if r["event"] == "request"]
    assert [r["resource_type"] for r in rows] == ["document", "stylesheet", "script", "xhr", "subdocument"]
    assert "secret" not in site_guard.ledger_path(gate).read_text() and "Thread-1" not in site_guard.ledger_path(gate).read_text()
    assert request_budget.count_real_by_type(gate) == {"document": 1, "stylesheet": 1, "script": 1, "xhr": 1, "subdocument": 1}
    b = site_guard.ledger_breakdown(gate)
    assert (b["documents"], b["subresources"], b["unknown_type"]) == (1, 4, 0)


def test_old_rows_without_a_type_are_unknown_not_guessed(gate, tmp_path):
    site_guard.ledger_append(gate, {"event": "request", "id": "old", "historical": True, "host": FORUM, "ts": "2026-10-17T16:38:00Z"})
    site_guard.note_real_request(f"https://{FORUM}/", gate)
    assert site_guard.ledger_breakdown(gate)["unknown_type"] == 2
    request_budget.record_real(gate)                                       # the old call signature still works
    assert request_budget.count_real_by_type(gate)["unknown"] == 2


def test_the_login_post_and_the_image_fetch_are_typed():
    # source-level: both call sites pass an explicit type
    src = open(fetch.__file__).read()
    assert '"login/reply POST" if method == "POST" else "page read", "api")' in src and '"image fetch", "image")' in src


# ---- F3: documents and sub-resources are counted apart; the tripwires
def test_sub_resources_never_touch_the_document_budget(gate):
    h = handler(gate)
    for _ in range(5):
        h(Route(f"https://{FORUM}/a.js", "script"))
    assert request_budget.usage(gate, "read")[0] == 0 if isinstance(request_budget.usage(gate, "read"), tuple) else request_budget.usage(gate, "read") == 0
    assert request_budget.total_used(gate, "pilot") == 0


def test_per_document_tripwire_aborts_the_rest_and_logs_once(gate, monkeypatch):
    monkeypatch.setattr(config, "SUBRESOURCE_MAX_PER_DOCUMENT", 60)
    h = handler(gate)
    doc = Route(f"https://{FORUM}/Thread-1")
    h(doc)
    routes = [Route(f"https://{FORUM}/r{i}.js", "script") for i in range(70)]
    for r in routes:
        h(r)
    assert [r.log for r in routes[:60]] == [["fetch", "fulfill"]] * 60
    assert [r.log for r in routes[60:]] == [["abort"]] * 10                 # aborted, never fetched
    ledger = lines(gate)
    assert sum(1 for r in ledger if r["event"] == "request") == 61          # 1 document + 60 sub-resources
    trips = [r for r in ledger if r["event"] == "tripwire"]
    assert len(trips) == 1 and trips[0]["kind"] == "per_document" and trips[0]["limit"] == 60
    assert request_budget.total_used(gate, "subresource_aborted") == 10
    late_doc = Route(f"https://{FORUM}/Thread-2")                            # a redirect of the document itself is never cut by the tripwire
    h(late_doc)
    assert late_doc.log == ["fetch", "fulfill"]


def test_the_state_is_per_document(gate):
    for _ in range(2):                                                       # two documents = two handlers: each gets its own 60
        h = handler(gate)
        routes = [Route(f"https://{FORUM}/r{i}.js", "script") for i in range(60)]
        for r in routes:
            h(r)
        assert all(r.log == ["fetch", "fulfill"] for r in routes)


def test_hourly_tripwire_spans_documents(gate, monkeypatch):
    monkeypatch.setattr(config, "SUBRESOURCE_MAX_PER_HOUR", 7)
    results = []
    for _ in range(2):
        h = handler(gate)
        for i in range(5):
            r = Route(f"https://{FORUM}/r{i}.css", "stylesheet")
            h(r)
            results.append(r.log[-1])
    assert results.count("fulfill") == 7 and results.count("abort") == 3
    trips = [r for r in lines(gate) if r["event"] == "tripwire"]
    assert [t["kind"] for t in trips] == ["per_hour"]                       # logged once for the document that hit it


def test_loopback_traffic_is_not_tripwired_or_ledgered(gate):
    h = handler(gate)
    routes = [Route(f"http://127.0.0.1:{config.MOCK_PORT}/r{i}.js", "script") for i in range(80)]
    for r in routes:
        h(r)
    assert all(r.log == ["fetch", "fulfill"] for r in routes) and not site_guard.ledger_path(gate).exists()


# ---- D-087 (audit M1): redirects / navigations of ONE document read are bounded and ledgered
def test_main_document_navigations_are_bounded_per_read(gate):
    h = handler(gate)
    routes = [Route(f"https://{FORUM}/hop{i}") for i in range(config.MAIN_DOCUMENT_MAX_HOPS + 3)]
    for r in routes:
        h(r)
    ok = 1 + config.MAIN_DOCUMENT_MAX_HOPS
    assert [r.log for r in routes[:ok]] == [["fetch", "fulfill"]] * ok and [r.log for r in routes[ok:]] == [["abort"]] * 2
    trips = [r for r in lines(gate) if r["event"] == "tripwire"]
    assert len(trips) == 1 and trips[0]["kind"] == "navigations"
    assert sum(1 for r in lines(gate) if r["event"] == "request") == ok                  # the aborted ones never left and were never ledgered
