"""D-089: the REAL route handler (core/fetch.py) driven by a REAL Chromium (Playwright) against the local mock forum - no stub requests, no fake route objects.
The mock is made to look like the real host (non-loopback decision patched, gate open) so the accounting code runs: image / media / font aborted before anything is logged or
sent, resource_type recorded, the 60-per-page tripwire, the redirect / navigation cap, documents versus sub-resources, and the session / ledger accounting.
If Chromium cannot run in an environment the whole module SKIPS with the reason (shown by `pytest -rs`); it never passes silently without having run."""
import os

import pytest
import requests

from core import config, fetch, rate_limiter, request_budget, site_guard

HOST = "127.0.0.1"


def _chromium_problem():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch(headless=True).close()
        return None
    except Exception as exc:  # noqa: BLE001 - whatever stops Chromium: the reason is reported
        return f"{type(exc).__name__}: {str(exc)[:160]}"


@pytest.fixture(scope="module", autouse=True)
def _need_chromium():
    problem = _chromium_problem()
    if problem and not os.environ.get("DARKWATCH_REQUIRE_CHROMIUM"):
        pytest.skip(f"real Chromium cannot run in this environment ({problem}); the route-guard behaviour is NOT verified here")
    if problem:
        pytest.fail(f"DARKWATCH_REQUIRE_CHROMIUM is set but Chromium cannot run: {problem}")


@pytest.fixture
def real(tmp_path, mock, monkeypatch):
    monkeypatch.setattr(site_guard, "is_loopback_host", lambda host: False)          # the mock plays the real forum host
    monkeypatch.setattr(site_guard, "real_host", lambda: HOST)
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    monkeypatch.setenv("DARKWATCH_LEDGER_PHASE", "session:cr")
    site_guard.write_signed_flag(tmp_path, site_guard.SESSION_GATE_FLAG, {"session_id": "cr"})
    site_guard.activate_session("cr")
    rate_limiter.configure(tmp_path, scale=0.0, pilot_cap=60, cap_kind="session:cr")
    yield tmp_path
    rate_limiter.configure(None)


def mock_paths(mock):
    return [p for _, p in requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]]


def ledger(d):
    return site_guard.ledger_read(d)


def test_the_real_handler_aborts_images_media_fonts_counts_types_and_trips_at_60(real, mock):
    result = fetch.fetch_page(mock.base_url + "/heavy?scripts=70", data_dir=real)
    assert result.status == 200 and "Heavy synthetic page" in result.html
    b = site_guard.ledger_breakdown(real, phase="session:cr")
    types = b["by_type"]
    # aborted types: nothing logged, nothing sent
    assert not {"image", "media", "font"} & set(types), types
    paths = mock_paths(mock)
    assert not [p for p in paths if p.startswith("/static/img") or p.endswith("f.woff2") or p.endswith("v.mp4")], paths           # they never reached the server
    # recorded types and counting: one document, exactly 60 sub-resources (the tripwire), never a URL in the ledger
    assert b["documents"] == 1 and b["subresources"] == config.SUBRESOURCE_MAX_PER_DOCUMENT == 60 and b["unknown_type"] == 0
    assert "stylesheet" in types and types.get("script", 0) >= 50
    assert request_budget.count_real_by_type(real) == types
    scripts_requested = [p for p in paths if p.startswith("/static/s") and p.endswith(".js")]
    assert 50 <= len(scripts_requested) <= 60                                                                                  # the rest were aborted before they left
    trips = [r for r in ledger(real) if r["event"] == "tripwire"]
    assert len(trips) == 1 and trips[0]["kind"] == "per_document" and trips[0]["phase"] == "session:cr"
    text = site_guard.ledger_path(real).read_text()
    assert "/static/" not in text and "heavy" not in text and "scripts=" not in text
    # the session accounting: ONE document read for the cap, however many lines the ledger has
    assert request_budget.total_used(real, "session:cr") == 1 and request_budget.total_used(real, "pilot") == 0
    assert request_budget.total_used(real, "subresource_aborted") >= 10
    assert all(r["host"] == HOST and r["method"] == "GET" for r in ledger(real) if r["event"] == "request")


def test_a_page_below_the_tripwire_is_not_cut(real, mock):
    fetch.fetch_page(mock.base_url + "/heavy?scripts=5", data_dir=real)
    b = site_guard.ledger_breakdown(real, phase="session:cr")
    assert b["documents"] == 1 and b["tripwires"] == 0 and b["by_type"]["script"] == 5 and b["by_type"]["stylesheet"] == 1


def test_redirect_hops_of_one_read_are_ledgered_and_bounded(real, mock):
    res = fetch.fetch_page(mock.base_url + "/redir/3", data_dir=real)                    # 3 hops + the landing page: 4 main requests, one read
    assert res.status == 200 and res.final_url == mock.base_url + "/redir/0" and "Landing page" in res.html          # the real final URL is reported (the login-redirect rule depends on it)
    b = site_guard.ledger_breakdown(real, phase="session:cr")
    assert b["documents"] == 4 and b["tripwires"] == 0 and request_budget.total_used(real, "session:cr") == 1
    with pytest.raises(fetch.SiteRequestError):                                           # 9 hops: cut after 1 + MAIN_DOCUMENT_MAX_HOPS ledgered requests; the browser never saw an answer
        fetch.fetch_page(mock.base_url + "/redir/9", data_dir=real)
    after = site_guard.ledger_breakdown(real, phase="session:cr")
    assert after["documents"] == 4 + 1 + config.MAIN_DOCUMENT_MAX_HOPS == 10 and after["tripwires"] == 1
    assert [r["kind"] for r in ledger(real) if r["event"] == "tripwire"] == ["redirects"]
    assert request_budget.total_used(real, "session:cr") == 2                             # two reads, however many hops each made
    seen = mock_paths(mock)
    assert {"/redir/3", "/redir/2", "/redir/1", "/redir/0", "/redir/9", "/redir/4"} <= set(seen) and "/redir/3" in seen
    assert "/redir/0" in seen and seen.count("/redir/0") == 1 and not [p for p in seen if p in ("/redir/3x",)]       # the cut chain stopped at /redir/4 (hop 5 of 9); it never reached the end


def test_the_session_cap_still_governs_the_reads_made_through_the_real_handler(real, mock):
    rate_limiter.configure(real, scale=0.0, pilot_cap=2, cap_kind="session:cr")
    fetch.fetch_page(mock.base_url + "/heavy?scripts=1", data_dir=real)
    fetch.fetch_page(mock.base_url + "/heavy?scripts=1", data_dir=real)
    with pytest.raises(request_budget.PilotCapReached):
        fetch.fetch_page(mock.base_url + "/heavy?scripts=1", data_dir=real)
    assert site_guard.ledger_breakdown(real, phase="session:cr")["documents"] == 2        # the third read never left


def test_a_process_that_is_not_the_session_is_refused_by_the_real_handler_path(real, mock, monkeypatch):
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/heavy?scripts=1", data_dir=real)
    assert not site_guard.ledger_path(real).exists()


def test_a_redirect_chain_that_leaves_the_forum_host_is_stopped_at_the_hop_that_does_it(real, mock):
    """With a real Chromium: hop 1 stays on the forum host, hop 2 points to ANOTHER host. Every hop must go through the guard (found by this test: only the first Location was checked)."""
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/out1", data_dir=real)
    paths = mock_paths(mock)
    assert "/out1" in paths and "/out2" in paths and "/heavy?scripts=1" not in paths and "/heavy" not in paths        # the other host was never contacted
    hosts = {r["host"] for r in ledger(real) if r["event"] == "request"}
    assert hosts == {HOST}


def test_a_relative_location_is_followed_and_reported(real, mock):
    res = fetch.fetch_page(mock.base_url + "/rel/start", data_dir=real)
    assert res.final_url == mock.base_url + "/rel/next" and "Relative landing" in res.html
    assert site_guard.ledger_breakdown(real, phase="session:cr")["documents"] == 2


def test_a_protocol_relative_location_to_another_host_is_refused(real, mock):
    with pytest.raises(site_guard.RealSiteRefused):
        fetch.fetch_page(mock.base_url + "/proto", data_dir=real)
    assert "/heavy?scripts=1" not in mock_paths(mock) and {r["host"] for r in ledger(real) if r["event"] == "request"} == {HOST}


def test_redirect_hops_of_sub_resources_count_against_the_sub_resource_tripwire(real, mock):
    """30 scripts x (1 request + 2 hops) = 90 requests; the cap is 60 sub-resource requests per page, hops included (audit M1)."""
    fetch.fetch_page(mock.base_url + "/heavyredir?n=30", data_dir=real)
    b = site_guard.ledger_breakdown(real, phase="session:cr")
    assert b["documents"] == 1 and b["subresources"] <= config.SUBRESOURCE_MAX_PER_DOCUMENT and b["tripwires"] == 1


@pytest.fixture
def form_session(real, mock):
    """A real BrowserSession whose routes use the production guard with the login POST allowed (what scripts/login_manual.py does)."""
    with fetch.BrowserSession(None, headless=True) as session:
        fetch.guard_session(session, data_dir=real, allow_login_post=True)
        yield session


@pytest.mark.parametrize("code", [301, 302, 303])
def test_a_post_answered_with_a_redirect_is_followed_as_a_GET_without_the_body(form_session, real, mock, code):
    page = form_session.context.new_page()
    page.goto(mock.base_url + f"/postform?code={code}")
    page.click("button")
    page.wait_for_load_state()
    log = [(m, p) for m, p in requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]]
    assert ("GET", "/after") in log and ("POST", "/after") not in log                # audit H1: never replayed as a POST
    after = [r for r in ledger(real) if r["event"] == "request"]
    assert [r["method"] for r in after][-2:] == ["POST", "GET"]                      # the ledger tells the truth about both


@pytest.mark.parametrize("code", [307, 308])
def test_a_post_answered_with_307_or_308_is_not_replayed(form_session, real, mock, code):
    page = form_session.context.new_page()
    page.goto(mock.base_url + f"/postform?code={code}")
    try:
        page.click("button")
        page.wait_for_load_state()
    except Exception:  # noqa: BLE001 - the navigation is aborted: that is the point
        pass
    log = requests.get(mock.base_url + "/__mock/state", timeout=5).json()["log"]
    assert ["POST", "/after"] not in [list(x) for x in log] and ["GET", "/after"] not in [list(x) for x in log]
