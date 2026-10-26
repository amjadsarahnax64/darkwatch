"""D-109: catch-up PRIORITY (leak prefix, spam signals only lower the rank, replies, views, older account), the automatic extra list page when the page boundary is crossed, and the
abnormal-page stop (parsed page with no css/js or no title: not stored, stage 1 stops, evidence saved, never a block)."""
import json
from datetime import datetime, timedelta

import pytest
import requests

from adapters.darkforums.list_scraper import ListPage, ThreadRow, parse_list_page
from core import catchup_rank, checkpoints, config, db, dedup, fetch, live_monitor, page_checks, rate_limiter, request_budget
from core.monitor_cycle import make_cycle
from tests.test_monitor import FakeSite

NOW = datetime(2026, 10, 25, 12, 0, 0)


def day(n):
    return (NOW - timedelta(days=n)).strftime("%Y-%m-%d %H:%M:%S")


class Site(FakeSite):
    """FakeSite whose rows carry dates and the list attributes: attrs = {tid: dict(prefix, replies, views, author_id, title, age)}; pages = list of id lists."""
    def __init__(self, pages, attrs=None, default_age=400):
        super().__init__(pages)
        self.attrs, self.default_age = attrs or {}, default_age

    def list_source(self, n):
        self.calls.append(("list", n))
        ids = self.pages[n - 1] if n <= len(self.pages) else []
        rows = []
        for i in ids:
            a = self.attrs.get(i, {})
            age = a.get("age", self.default_age)
            rows.append(ThreadRow(f"t-{i}", str(i), f"http://x/{i}", a.get("title", f"title {i}"), prefix=a.get("prefix", ""), replies=a.get("replies", 2), views=a.get("views", 100),
                                  started_at=None if age is None else day(age), author_id=a.get("author_id")))
        return ListPage(threads=rows, current_page=n)


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "p.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    real = live_monitor.row_age_days
    monkeypatch.setattr(live_monitor, "row_age_days", lambda row, now=None: real(row, NOW))
    yield conn, dedup.ensure_site(conn), tmp_path
    conn.close()
    rate_limiter.configure(None)


def store(conn, site, tid):
    from adapters.darkforums.thread_scraper import ThreadData
    dedup.store_thread(conn, site, ThreadData(f"t-{tid}", str(tid), f"http://x/{tid}", f"stored {tid}", body_text="b"), None, origin="live")


def cyc(env, fake, catchup=0, pages=1, max_leaks=50):
    conn, site, tmp = env
    return make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp,
                      session={"max_leaks": max_leaks, "max_pages": pages, "baseline": 1, "id": "w1", "watch": True, "catchup": catchup})


def fetched(fake):
    return [c[1] for c in fake.calls if c[0] == "thread"]


def filler(n=12, start=60):
    return list(range(start, start - n, -1))


# ---------------------------------------------------------------- the rank itself
def row(**kw):
    base = dict(source_post_id="t-1", tid="1", url="u", title="a title", prefix="", replies=2, views=100, author_id=None)
    base.update(kw)
    return ThreadRow(**base)


def test_rank_order_leak_prefix_then_spam_then_replies_views_then_older_account_unknown_last():
    rows = {
        "labelled_many_replies": row(prefix="DATABASE", replies=9, views=500, title="x1"),
        "labelled_few_replies": row(prefix="DOCUMENTS", replies=1, views=900, title="x2"),
        "plain_old_account": row(replies=3, views=300, author_id=100000, title="x3"),
        "plain_new_account": row(replies=3, views=300, author_id=111000, title="x4"),
        "plain_unknown_account": row(replies=3, views=300, author_id=None, title="x5"),
        "spam_no_replies": row(replies=0, views=30, title="x6"),
        "spam_money": row(replies=5, views=500, title="MAKE 400$ IN 20 MINUTES", author_id=1),
    }
    order = sorted(rows, key=lambda k: catchup_rank.rank_key(rows[k]))
    assert order == ["labelled_many_replies", "labelled_few_replies", "plain_old_account", "plain_new_account", "plain_unknown_account", "spam_money", "spam_no_replies"]
    assert [catchup_rank.spam_signals(rows[k]) for k in ("spam_no_replies", "spam_money")] == [["no_replies_few_views"], ["money_title"]]
    assert catchup_rank.spam_signals(rows["labelled_few_replies"]) == [] and catchup_rank.spam_signals(row(prefix="DATABASE", replies=0, views=1)) == []


def test_a_title_posted_twice_ranks_both_copies_down_but_does_not_exclude_them():
    a, b, c = row(title="Same Title!", replies=4, views=400), row(title="same   title", replies=4, views=400), row(title="Other", replies=4, views=400)
    dup = catchup_rank.duplicated([a, b, c])
    assert catchup_rank.spam_signals(a, dup) == ["duplicate_title"] and catchup_rank.spam_signals(c, dup) == []
    assert sorted([a, b, c], key=lambda r: catchup_rank.rank_key(r, dup))[0] is c


def test_the_list_parser_reads_the_account_id_when_the_author_link_has_one():
    raw = open("tests/fixtures/real_html/list_page.html", encoding="utf-8").read()
    page = parse_list_page(raw.replace("https://darkforums.as/User-x", "https://darkforums.as/User-110234"), "https://darkforums.as/Forum-Databases", NOW)
    assert page.threads and {r.author_id for r in page.threads} == {110234}
    plain = parse_list_page(raw, "https://darkforums.as/Forum-Databases", NOW)
    assert {r.author_id for r in plain.threads} == {None}                           # the sanitised fixture's authors are `User-x`: unknown, never a crash
    assert any(r.prefix == "DATABASE" for r in plain.threads)


# ---------------------------------------------------------------- stage 1
def test_stage_1_takes_the_labelled_leak_threads_before_spam_when_the_cap_is_small_and_still_takes_spam_when_slots_remain(env):
    conn, site, tmp = env
    store(conn, site, 100)
    attrs = {130: dict(age=1, replies=0, views=25, title="MAKE 400$ IN 20 MINUTES"), 129: dict(age=1, replies=0, views=25, title="MAKE 400$ IN 20 MINUTES"),
             128: dict(age=1, prefix="DATABASE", replies=3, views=300, title="(shop.example) database 2026"), 127: dict(age=1, prefix="DATABASE", replies=0, views=90, title="Peru clinic database"),
             126: dict(age=1, replies=0, views=20, title="free followers")}
    fake = Site([[130, 129, 128, 127, 126] + filler()], attrs)
    out = cyc(env, fake, catchup=2)(lambda: None)
    assert fetched(fake) == ["t-128", "t-127"]                                      # both labelled threads, best first, although the spam is newer / has higher ids
    assert out["ranked_down"] == 3 and out["catchup_overflow"] == 3                 # the three spam-looking rows are ranked down, NOT excluded: left unseen for stage 2


def test_with_slots_to_spare_the_spam_is_fetched_too_after_the_labelled_threads(env):
    conn, site, tmp = env
    store(conn, site, 100)
    attrs = {130: dict(age=1, replies=0, views=25, title="MAKE 400$ IN 20 MINUTES"), 129: dict(age=1, replies=0, views=25, title="free followers"),
             128: dict(age=1, prefix="DATABASE", replies=3, views=300, title="(shop.example) database 2026"), 127: dict(age=1, prefix="DATABASE", replies=0, views=90, title="Peru clinic database")}
    fake = Site([[130, 129, 128, 127] + filler()], attrs)
    cyc(env, fake, catchup=10)(lambda: None)
    assert fetched(fake)[:2] == ["t-128", "t-127"] and set(fetched(fake)) == {"t-130", "t-129", "t-128", "t-127"}


def test_a_page_with_only_spam_is_still_fetched_within_the_caps(env):
    conn, site, tmp = env
    store(conn, site, 100)
    attrs = {i: dict(age=0.1, replies=0, views=22, title=f"MAKE {i}$ IN 20 MINUTES") for i in (140, 139, 138)}
    fake = Site([[140, 139, 138] + filler()], attrs)
    out = cyc(env, fake, catchup=3)(lambda: None)
    assert sorted(fetched(fake)) == ["t-138", "t-139", "t-140"] and out["catchup_stored"] == 3


# ---------------------------------------------------------------- stage 2
def test_stage_2_gives_its_three_slots_to_the_best_ranked_overflow_rows(env):
    conn, site, tmp = env
    store(conn, site, 100)
    spam = [150, 149, 148, 147]
    good = [140, 139]
    attrs = {**{i: dict(age=1, replies=0, views=20, title=f"free money {i}") for i in spam}, **{i: dict(age=1, prefix="DATABASE", replies=2, views=200, title=f"real leak {i}") for i in good}}
    fake = Site([[300] + spam + good + filler()], attrs)
    attrs[300] = dict(age=0.1, prefix="DATABASE", replies=1, views=50, title="fresh leak")
    cyc(env, fake, catchup=1)(lambda: None)                                          # baseline: the best-ranked row (t-140: labelled, 2 replies, 200 views) is fetched; 6 eligible rows stay unseen
    assert fetched(fake) == ["t-140"]
    fake.calls.clear()
    out = cyc(env, fake, catchup=1)(lambda: None)
    assert set(out["stage2_fetched"]) == {"t-139", "t-300", "t-150"} and set(fetched(fake)) == {"t-139", "t-300", "t-150"}      # the 2 labelled rows first, then ONE spam row (the 3-slot cap)
    assert out["overflow_deferred"] == 3 and out["skipped_bumped"] == 0


# ---------------------------------------------------------------- the automatic extra list page
def _boundary_site(crossing):
    p1 = list(range(300, 280, -1))
    p2 = [270] + list(range(200, 181, -1))
    attrs = {i: dict(age=400) for i in p1 + p2}
    attrs[270] = dict(age=0.5 if crossing else 400)       # the LAST row of page 2 is recent (crossing) or old (not)
    p2 = p2[1:] + [270]
    p3 = [260, 259] + list(range(150, 140, -1))
    attrs.update({260: dict(age=0.4), 259: dict(age=0.3)})
    return Site([p1, p2, p3], attrs)


def _prime(env, fake, pages):
    conn, site, tmp = env
    store(conn, site, 100)
    checkpoints.set(conn, "watch_seen:w1", json.dumps([f"t-{i}" for p in fake.pages[:pages] for i in p if i != 270]))      # a finished baseline: every row seen except the (possible) crossing row
    checkpoints.set(conn, "watch_max_tid:w1", "300")


def test_the_third_list_page_is_read_only_when_the_boundary_is_crossed_and_only_with_pages_2_or_more(env):
    conn, site, tmp = env
    fake = _boundary_site(crossing=True)
    _prime(env, fake, 2)
    out = cyc(env, fake, pages=2)(lambda: None)
    assert [c[1] for c in fake.calls if c[0] == "list"] == [1, 2, 3] and out["auto_pages"] == 1 and out["list_boundary_crossed"] is True and out["live_pages"] == 3
    assert "t-260" in fetched(fake) or "t-259" in fetched(fake)                      # rows of the extra page are judged like any other row
    # not crossed: exactly 2 pages
    conn.execute("DELETE FROM checkpoints WHERE key LIKE 'watch_%'")
    conn.commit()
    quiet = _boundary_site(crossing=False)
    _prime(env, quiet, 2)
    out = cyc(env, quiet, pages=2)(lambda: None)
    assert [c[1] for c in quiet.calls if c[0] == "list"] == [1, 2] and out["auto_pages"] == 0 and out["list_boundary_crossed"] is False


def test_with_pages_1_a_crossing_is_reported_but_no_extra_page_is_read_and_pages_3_never_reads_a_fourth(env):
    conn, site, tmp = env
    fake = _boundary_site(crossing=True)
    fake.pages = [fake.pages[1]]                      # page 1 now ends with the recent unseen row
    _prime(env, fake, 1)
    checkpoints.set(conn, "watch_seen:w1", json.dumps([f"t-{i}" for i in fake.pages[0] if i != 270]))
    out = cyc(env, fake, pages=1)(lambda: None)
    assert [c[1] for c in fake.calls if c[0] == "list"] == [1] and out["auto_pages"] == 0 and out["list_boundary_crossed"] is True
    conn.execute("DELETE FROM checkpoints WHERE key LIKE 'watch_%'")
    conn.commit()
    three = _boundary_site(crossing=True)
    three.pages = [three.pages[0], three.pages[0][:5], three.pages[1]]
    _prime(env, three, 3)
    checkpoints.set(conn, "watch_seen:w1", json.dumps([f"t-{i}" for p in three.pages for i in p if i != 270]))
    out = cyc(env, three, pages=3)(lambda: None)
    assert [c[1] for c in three.calls if c[0] == "list"] == [1, 2, 3] and out["auto_pages"] == 0


class ReadingSite(Site):
    def list_source(self, n):
        rate_limiter.wait_turn("read")
        return super().list_source(n)

    def thread_source(self, row):
        rate_limiter.wait_turn("read")
        return super().thread_source(row)


def test_the_extra_page_is_a_charged_read_and_the_session_cap_still_bites(env):
    conn, site, tmp = env
    rate_limiter.configure(tmp, scale=0.0, pilot_cap=3, cap_kind="session:w1")
    base = _boundary_site(crossing=True)
    fake = ReadingSite(base.pages, base.attrs)
    _prime(env, fake, 2)
    with pytest.raises(request_budget.PilotCapReached):
        cyc(env, fake, pages=2)(lambda: None)                                        # 2 pages + the automatic 3rd = 3 reads = cap; the thread fetches after it are refused
    assert request_budget.total_used(tmp, "session:w1") == 3
    rate_limiter.configure(None)


# ---------------------------------------------------------------- the abnormal-page rule (a stop, not a block)
class Page:
    def __init__(self, subresources, html="<html><body><div class='post classic'><div class='post_body'>x</div></div></body></html>"):
        self.status, self.url, self.final_url, self.html, self.subresources, self.ledger_id = 200, "https://f/Thread-1?x=1", "https://f/Thread-1?x=1", html, subresources, "abc123"


class Data:
    def __init__(self, title):
        self.title = title


@pytest.fixture
def baseline(monkeypatch):
    monkeypatch.setitem(fetch.ASSET_BASELINE, "max", 13)
    yield


def test_no_assets_and_no_title_are_abnormal_only_after_a_page_with_assets_was_seen(tmp_path, monkeypatch):
    monkeypatch.setitem(fetch.ASSET_BASELINE, "max", 0)
    page_checks.check_thread_page(Page(0), Data("a title"), data_dir=tmp_path)           # fresh process / the mock: zero assets is normal
    monkeypatch.setitem(fetch.ASSET_BASELINE, "max", 13)
    page_checks.check_thread_page(Page(22), Data("a title"), data_dir=tmp_path)
    with pytest.raises(page_checks.AbnormalPage, match="no_assets"):
        page_checks.check_thread_page(Page(0), Data("a title"), data_dir=tmp_path)
    with pytest.raises(page_checks.AbnormalPage, match="no_title"):
        page_checks.check_thread_page(Page(22), Data("  "), data_dir=tmp_path)
    with pytest.raises(page_checks.AbnormalPage, match="no_assets\\+no_title"):
        page_checks.check_thread_page(Page(0), Data(""), data_dir=tmp_path)
    assert not (tmp_path / "BLOCKED.flag").exists()                                      # a stop, never a block


def test_an_abnormal_page_saves_evidence_without_the_page_or_the_query(tmp_path, baseline):
    with pytest.raises(page_checks.AbnormalPage):
        page_checks.check_thread_page(Page(0), Data("t"), data_dir=tmp_path)
    [name] = list((tmp_path / "block_evidence").glob("*.json"))
    rec = json.loads(name.read_text())
    assert rec["rule"] == "abnormal_page:no_assets" and rec["kind"] == "stop_not_block" and rec["subresources"] == 0 and rec["ledger_id"] == "abc123" and rec["path"] == "/Thread-1"
    assert "x=1" not in json.dumps(rec) and rec["full_html_saved"] is False and not list((tmp_path / "block_evidence").glob("*.html"))


def test_an_abnormal_page_ends_stage_1_nothing_is_stored_for_it_and_the_rest_stay_unseen(env, baseline):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = Site([[140, 139, 138] + filler()], {i: dict(age=1, prefix="DATABASE", replies=2, views=100) for i in (140, 139, 138)})
    real = fake.thread_source

    def thread_source(r):
        data = real(r)
        subs = 0 if r.source_post_id == "t-139" else 22                                   # the 2nd page of the plan has no assets at all
        page_checks.check_thread_page(Page(subs), data, data_dir=tmp)
        return data
    limits = {"max_leaks": 50, "max_pages": 1, "baseline": 1, "id": "w1", "watch": True, "catchup": 5}
    out = make_cycle(conn, site, fake.list_source, thread_source, data_dir=tmp, session=limits)(lambda: None)
    assert out["stage1_stopped"].startswith("t-139: AbnormalPage") and out["catchup_stored"] == 1
    stored = {r[0] for r in conn.execute("SELECT source_post_id FROM raw_leaks")}
    assert "t-140" in stored and "t-139" not in stored and "t-138" not in stored
    seen = set(json.loads(checkpoints.get(conn, "watch_seen:w1")))
    assert "t-139" not in seen and "t-138" not in seen                                    # the abnormal one is retried, the untried one goes to stage 2
    assert not (tmp / "BLOCKED.flag").exists() and len(list((tmp / "block_evidence").glob("*.json"))) == 1


@pytest.fixture
def chromium_threads(site, mock, monkeypatch):
    from core import site_guard
    monkeypatch.setattr(site_guard, "is_loopback_host", lambda host: False)
    monkeypatch.setattr(site_guard, "real_host", lambda: "127.0.0.1")
    monkeypatch.setattr(site_guard, "_ACTIVE_SESSION", None)
    monkeypatch.setenv("DARKWATCH_LEDGER_PHASE", "session:ab")
    site_guard.write_signed_flag(site, site_guard.SESSION_GATE_FLAG, {"session_id": "ab"})
    site_guard.activate_session("ab")
    requests.post(mock.base_url + "/__mock/control", json={"reset_log": True, "thread_page_type": "", "total_pages": 1}, timeout=5)
    rate_limiter.configure(site, scale=0.0, pilot_cap=60, cap_kind="session:ab")
    yield site, mock
    rate_limiter.configure(None)
    requests.post(mock.base_url + "/__mock/control", json={"thread_page_type": "", "mode": "normal", "total_pages": 3}, timeout=5)


def test_real_chromium_normal_assets_no_assets_and_no_title_pages(chromium_threads, monkeypatch):
    from adapters.darkforums import auth
    from core import block_detector
    from tools import run_backfill
    site, mock = chromium_threads
    session_path = str(site / "s.json")
    auth.login(session_path, data_dir=site, notify=lambda m: None)
    monitor = block_detector.BlockMonitor(data_dir=site, detector=block_detector.BlockDetector(status_streak_limit=0), notify=lambda m: None)
    row = ThreadRow("t-3", "3", mock.base_url + "/Thread-Synthetic-3", "t")
    monkeypatch.setitem(fetch.ASSET_BASELINE, "max", 0)
    with fetch.BrowserSession(session_path) as session:
        _, thread_source = run_backfill.make_sources(session, mock.base_url, "/Forum-Databases", data_dir=site, monitor=monitor)
        requests.post(mock.base_url + "/__mock/control", json={"thread_page_type": "thread_with_assets"}, timeout=5)
        data = thread_source(row)                                                           # a page WITH css/js: normal, and it teaches the process that this site has assets
        assert data.title and fetch.ASSET_BASELINE["max"] >= config.ABNORMAL_ASSET_BASELINE_MIN
        requests.post(mock.base_url + "/__mock/control", json={"thread_page_type": ""}, timeout=5)
        with pytest.raises(page_checks.AbnormalPage, match="no_assets"):                    # the mock's ordinary thread page loads no assets: now abnormal
            thread_source(row)
        requests.post(mock.base_url + "/__mock/control", json={"thread_page_type": "thread_post_without_title"}, timeout=5)
        with pytest.raises(page_checks.AbnormalPage, match="no_title"):
            thread_source(row)
    rules = sorted(json.loads(p.read_text())["rule"] for p in (site / "block_evidence").glob("*.json"))
    assert rules == ["abnormal_page:no_assets", "abnormal_page:no_assets+no_title"] or rules[0].startswith("abnormal_page:")
    assert not (site / "BLOCKED.flag").exists()


def test_the_plan_states_priority_auto_page_abnormal_page_and_the_extra_worst_case():
    import argparse
    from tools import run_session
    ns = argparse.Namespace(minutes=90, leaks=5, reads=40, pages=2, watch=True, interval=None, first_delay_max=None, yes=False, plan=False, allow_relogin=0, catchup=10)
    text = run_session.plan_text(ns, "s1", 0)
    assert "automatic extra list page: with --pages 2 one more list page (page 3)" in text and "worst case +4 reads in this plan" in text
    assert "catch-up priority (never exclusion): labelled leak threads (DATABASE, DOCUMENTS) first" in text and "only rank a thread DOWN" in text
    assert "abnormal page: a thread page that parses but shows no css/js" in text and "a stop, not a block" in text
    ns.pages = 1
    one = run_session.plan_text(ns, "s1", 0)
    assert "automatic extra list page: off for this plan" in one and "REPORTED as list_boundary_crossed" in one
    ns.pages = 3
    assert "automatic extra list page: off" in run_session.plan_text(ns, "s1", 0)


# ---------------------------------------------------------------- audit D-109 follow-ups
def test_live_rows_are_fetched_best_ranked_first_not_last(env):
    conn, site, tmp = env
    store(conn, site, 100)
    fake = Site([[300, 299, 298] + filler()], {300: dict(age=0.1, replies=0, views=10, title="MAKE 400$ IN 20 MINUTES"), 299: dict(age=0.1, replies=1, views=50, title="plain"),
                                                298: dict(age=0.1, prefix="DATABASE", replies=2, views=200, title="labelled leak")})
    cyc(env, fake)(lambda: None)                                                      # baseline marks the page seen
    fake.calls.clear()
    fake.pages = [[310, 309, 308, 300, 299, 298] + filler()]
    fake.attrs.update({310: dict(age=0.05, replies=0, views=5, title="free robux"), 309: dict(age=0.05, replies=3, views=90, title="plain news"),
                       308: dict(age=0.05, prefix="DATABASE", replies=1, views=60, title="new labelled leak")})
    cyc(env, fake)(lambda: None)
    assert fetched(fake) == ["t-308", "t-309", "t-310"]                               # labelled first, spam-looking last; a stop after the first read still has the best one


def _crossing(env, last_attrs, store_last=False, seen_last=False, empty_page_2=False, pages=2):
    conn, site, tmp = env
    store(conn, site, 100)
    p1 = list(range(300, 280, -1))
    p2 = [] if empty_page_2 else list(range(200, 181, -1)) + [270]
    fake = Site([p1, p2, [260] + filler(5, 150)][:max(pages, 2)] if pages >= 2 else [p2 or p1], {i: dict(age=400) for i in p1 + p2} | {270: last_attrs, 260: dict(age=0.3)})
    known = [f"t-{i}" for i in p1 + p2 if i != 270 or seen_last]
    checkpoints.set(conn, "watch_seen:w1", json.dumps(known))
    checkpoints.set(conn, "watch_max_tid:w1", "300")
    if store_last:
        store(conn, site, 270)
    return fake


@pytest.mark.parametrize("name,kwargs,extra_expected", [
    ("unseen_recent_last_row", dict(last_attrs=dict(age=0.5)), True),
    ("last_row_old", dict(last_attrs=dict(age=400)), False),
    ("last_row_without_a_date", dict(last_attrs=dict(age=None)), False),
    ("last_row_already_seen", dict(last_attrs=dict(age=0.5), seen_last=True), False),
    ("last_row_already_stored", dict(last_attrs=dict(age=0.5), store_last=True), False),
    ("page_2_is_empty", dict(last_attrs=dict(age=0.5), empty_page_2=True), False),
])
def test_the_extra_list_page_condition_one_by_one(env, name, kwargs, extra_expected):
    fake = _crossing(env, **kwargs)
    out = cyc(env, fake, pages=2)(lambda: None)
    pages_read = [c[1] for c in fake.calls if c[0] == "list"]
    assert (pages_read == [1, 2, 3]) is extra_expected, (name, pages_read)
    assert out["auto_pages"] == (1 if extra_expected else 0)


def test_the_older_account_wins_a_tie_and_an_unknown_account_comes_last_in_stage_1(env):
    conn, site, tmp = env
    store(conn, site, 100)
    attrs = {i: dict(age=1, replies=2, views=100, title=f"same level {i}") for i in (140, 139, 138)}
    attrs[140]["author_id"], attrs[139]["author_id"], attrs[138]["author_id"] = 111000, 100500, None
    fake = Site([[140, 139, 138] + filler()], attrs)
    cyc(env, fake, catchup=3)(lambda: None)
    assert fetched(fake) == ["t-139", "t-140", "t-138"]


def test_more_than_two_abnormal_pages_in_one_cycle_end_the_reading_of_the_cycle(env):
    conn, site, tmp = env
    store(conn, site, 100)
    ids = [310, 309, 308, 307, 306]
    fake = Site([ids + filler()], {i: dict(age=0.1, replies=1, views=60, title=f"thread {i}") for i in ids})
    cyc(env, fake)(lambda: None)                                                          # baseline
    fake.calls.clear()
    fake.pages = [[320 + k for k in range(5, 0, -1)] + ids + filler()]
    fake.attrs.update({320 + k: dict(age=0.05, replies=1, views=60, title=f"newer {k}") for k in range(1, 6)})

    class AbnormalPage(ValueError):
        pass

    def broken(row):
        fake.calls.append(("thread", row.source_post_id))
        raise AbnormalPage("no_assets")
    conn2, site2, tmp2 = env
    from core import live_monitor as lm
    result = lm.CycleResult()
    lm._fetch_store(conn2, site2, [ThreadRow(f"t-{i}", str(i), "u", "t") for i in range(330, 325, -1)], broken, lambda: None, result, None, abnormal_limit=config.ABNORMAL_PAGES_PER_CYCLE)
    assert [c[1] for c in fake.calls if c[0] == "thread"] == ["t-330", "t-329"] and result.abnormal_stopped.startswith("2 abnormal pages") and len(result.unfetched) == 3


def test_pushes_deferred_by_analysis_only_mode_go_out_at_the_start_of_a_quiet_cycle_too(env, monkeypatch):
    from core import analysis_mode, palestine_notify
    conn, site, tmp = env
    store(conn, site, 100)
    leak_id = conn.execute("SELECT id FROM leaks LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at, acknowledged) VALUES (?, 'palestine_leak', 'critical', 'm', datetime('now'), 0)", (leak_id,))
    conn.commit()
    checkpoints.set(conn, f"discord_pending:{leak_id}", "analysis_only")
    sent = []
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda msg: sent.append(msg) or True)
    fake = Site([list(range(300, 280, -1))])
    cyc(env, fake)(lambda: None)                                                          # a quiet baseline cycle: no new leak, no analysis, still the push goes out
    assert len(sent) == 1 and palestine_notify.pending_ids(conn) == []
    assert not analysis_mode.is_on()


def test_a_pending_push_whose_alert_is_gone_or_not_critical_is_dropped_not_sent(env, monkeypatch):
    from core import palestine_notify
    conn, site, tmp = env
    store(conn, site, 100)
    leak_id = conn.execute("SELECT id FROM leaks LIMIT 1").fetchone()[0]
    conn.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at, acknowledged) VALUES (?, 'palestine_leak', 'normal', 'm', datetime('now'), 0)", (leak_id,))
    conn.commit()
    checkpoints.set(conn, f"discord_pending:{leak_id}", "analysis_only")
    sent = []
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda msg: sent.append(msg) or True)
    assert palestine_notify.renotify_pending(conn, data_dir=tmp) == [(leak_id, "gone")] and sent == []
    assert palestine_notify.pending_ids(conn) == []


# ---------------------------------------------------------------- D-110: the old backfill is forbidden on the real site
def test_the_old_backfill_is_refused_for_a_real_host_in_both_entry_points(tmp_path, capsys):
    from tools import run_backfill, run_monitor
    assert run_backfill.main(["--start", "--base-url", "https://forum.example/", "--db", str(tmp_path / "b.db"), "--data-dir", str(tmp_path)]) == 2
    assert "FORBIDDEN on the real site" in capsys.readouterr().out
    assert run_monitor.main(["--start", "--with-backfill", "--base-url", "https://forum.example/", "--db", str(tmp_path / "m.db"), "--data-dir", str(tmp_path)]) == 2
    assert "FORBIDDEN on the real site" in capsys.readouterr().out


# ---------------------------------------------------------------- D-110: the summary says how many eligible candidates were left unfetched and why
def test_the_summary_counts_eligible_candidates_left_unfetched_and_the_reason(env):
    from tools import run_session
    conn, site, tmp = env
    store(conn, site, 100)
    ids = [150, 149, 148, 147, 146, 145]
    fake = Site([ids + filler()], {i: dict(age=1, prefix="DATABASE", replies=2, views=100, title=f"leak {i}") for i in ids})
    cyc(env, fake, catchup=2, max_leaks=2)(lambda: None)                              # baseline: 2 fetched, 4 beyond --catchup stay unseen
    n = run_session._db_numbers(str(tmp / "p.db"), "w1", 0)
    assert n["unfetched_cycle"] == "baseline" and n["unfetched_last"] == {"catchup_cap": 4}
    cyc(env, fake, catchup=2, max_leaks=10)(lambda: None)                              # stage 2 takes 3 of the 4 waiting rows; 1 is beyond the 3 slots
    n = run_session._db_numbers(str(tmp / "p.db"), "w1", 0)
    assert n["unfetched_peak"] == 4 and n["unfetched_last"] == {"stage2_cap": 1} and n["unfetched_overflow_left"] == 1 and n["unfetched_cycle"].startswith("cycle")
    text = run_session.summary(type("A", (), {"minutes": 60, "leaks": 5, "reads": 40, "pages": 1, "watch": True, "db": str(tmp / "p.db")})(), tmp, "w1", 0.0, "finished: x", 0)[0]
    assert "مرشحين مؤهلين" in text and "ما انجلبوا" in text


def test_a_summary_without_watch_data_says_so(env):
    from tools import run_session
    conn, site, tmp = env
    text = run_session.summary(type("A", (), {"minutes": 60, "leaks": 5, "reads": 40, "pages": 1, "watch": True, "db": str(tmp / "p.db")})(), tmp, "none", 0.0, "finished: x", 0)[0]
    assert "ما في بيانات" in text
