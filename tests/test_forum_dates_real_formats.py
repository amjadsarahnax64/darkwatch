"""D-104: the list-row start date parser against the REAL formats seen in the live list (owner screenshot, 2026-10-25): `dd-mm-yy, hh:mm AM/PM` (two-digit year, 12 h clock) and the relative forms
`N hour(s)/minute(s) ago`, `Yesterday`, `Today`. Plus what the age rule decides and that an unreadable date is counted (date_unreadable), never silent."""
from datetime import datetime
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from adapters.darkforums.dates import parse_forum_datetime
from adapters.darkforums.list_scraper import ListPage, ThreadRow, parse_list_page
from core import checkpoints, config, db, dedup, live_monitor, rate_limiter
from core.monitor_cycle import make_cycle
from tests.test_monitor import FakeSite

NOW = datetime(2026, 10, 25, 12, 0, 0)             # "now" on the site's clock for every expectation below
FIX = Path(__file__).parent / "fixtures" / "real_like" / "list_page.html"

REAL = [   # (text exactly as seen, parsed value, age in days vs NOW, fetched by the 7-day age rule?)
    ("23-10-26, 10:45 PM", datetime(2026, 10, 23, 22, 45), True),      # Smith Douglas Homes / Clinica Vesalio
    ("07-09-23, 11:26 PM", datetime(2023, 9, 7, 23, 26), False),
    ("22-08-25, 07:02 PM", datetime(2025, 8, 22, 19, 2), False),
    ("19-08-25, 03:16 PM", datetime(2025, 8, 19, 15, 16), False),
    ("26-08-26, 11:15 AM", datetime(2026, 8, 26, 11, 15), False),      # 2026 but 60 days old
    ("17-08-25, 02:43 AM", datetime(2025, 8, 17, 2, 43), False),
    ("1 hour ago", datetime(2026, 10, 25, 11, 0, 0), True),
    ("5 minutes ago", datetime(2026, 10, 25, 11, 55, 0), True),
    ("a minute ago", datetime(2026, 10, 25, 11, 59, 0), True),
    ("Yesterday", datetime(2026, 10, 24, 0, 0), True),
    ("Today", datetime(2026, 10, 25, 0, 0), True),
    ("Yesterday, 09:30 PM", datetime(2026, 10, 24, 21, 30), True),
    ("Today, 12:05 AM", datetime(2026, 10, 25, 0, 5), True),
    ("Today, 10:04 AM", datetime(2026, 10, 25, 10, 4), True),
]


@pytest.mark.parametrize("text,expected,fetched", REAL)
def test_the_parser_returns_the_expected_datetime_for_every_real_format(text, expected, fetched):
    assert parse_forum_datetime(text, NOW) == expected
    row = ThreadRow("t-1", "1", "u", "t", started_at=expected.isoformat(sep=" "))
    assert live_monitor.is_recent(row, config.WATCH_CATCHUP_MAX_AGE_DAYS, NOW) is fetched


@pytest.mark.parametrize("text", ["24-10-126, 10:45 PM", "24-10-1, 10:45 PM", "", "Sometime", "32-13-26, 10:45 PM", "23-10-26, 13:45 PM", "23/10/26 10:45", "ago 1 hour", None])
def test_unreadable_texts_give_none(text):
    assert parse_forum_datetime(text, NOW) is None


def _page_with(date_html_list):
    """The real-like fixture list page with its first row cloned once per date: the date element gets the given inner HTML (title attributes included, as on the site)."""
    soup = BeautifulSoup(FIX.read_text(encoding="utf-8"), "html.parser")
    rows = soup.select("tr.inline_row")
    template_html, parent = str(rows[0]), rows[0].parent
    for r in rows:
        r.decompose()
    for n, inner in enumerate(date_html_list, start=1):
        row = BeautifulSoup(template_html, "html.parser").select_one("tr.inline_row")
        row.select_one("span[id^=tid_]")["id"] = f"tid_{900 + n}"
        row.select_one("span[id^=tid_] a")["href"] = f"Thread-Synthetic-{900 + n}"
        row.select_one(".forum-display__thread-date").clear()
        row.select_one(".forum-display__thread-date").append(BeautifulSoup(inner, "html.parser"))
        parent.append(row)
    return str(soup)


def test_the_list_parser_reads_the_real_markup_variants():
    variants = ["23-10-26, 10:45 PM", "<span title='05-07-24, 02:34 PM'>Today</span>, 10:04 AM", "1 hour ago", "Yesterday", "garbled"]
    page = parse_list_page(_page_with(variants), "https://forum.example/Forum-Databases", NOW)
    got = [r.started_at for r in page.threads]
    assert got == ["2026-10-23 22:45:00", "2026-10-25 10:04:00", "2026-10-25 11:00:00", "2026-10-24 00:00:00", None]
    assert page.threads[-1].started_text == "garbled"


# ---- an unreadable date is "not fetched, counted as date_unreadable" in both stages and in the session summary
class DatedSite(FakeSite):
    def __init__(self, pages, texts):
        super().__init__(pages)
        self.texts = texts

    def list_source(self, n):
        self.calls.append(("list", n))
        ids = self.pages[n - 1] if n <= len(self.pages) else []
        rows = []
        for i in ids:
            text = self.texts.get(i, "17-08-25, 02:43 AM")
            at = parse_forum_datetime(text, NOW)
            rows.append(ThreadRow(f"t-{i}", str(i), f"http://x/{i}", f"title {i}", views=1, replies=2, started_text=text, started_at=at.isoformat(sep=" ") if at else None))
        return ListPage(threads=rows, current_page=n)


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "d.db"
    db.init_db(path)
    conn = db.connect(path)
    rate_limiter.configure(tmp_path, scale=0.0)
    real = live_monitor.row_age_days
    monkeypatch.setattr(live_monitor, "row_age_days", lambda row, now=None: real(row, NOW))
    yield conn, dedup.ensure_site(conn), tmp_path
    conn.close()
    rate_limiter.configure(None)


def cyc(env, fake, catchup):
    conn, site, tmp = env
    return make_cycle(conn, site, fake.list_source, fake.thread_source, data_dir=tmp,
                      session={"max_leaks": 5, "max_pages": 1, "baseline": 1, "id": "w1", "watch": True, "catchup": catchup})


def test_unreadable_dates_are_counted_in_stage_1_and_stage_2_and_never_fetched(env):
    from adapters.darkforums.thread_scraper import ThreadData
    conn, site, tmp = env
    dedup.store_thread(conn, site, ThreadData("t-100", "100", "u", "stored", body_text="b"), None, origin="live")
    texts = {120: "23-10-26, 10:45 PM", 118: "weird date 1", 117: "", 95: "Yesterday", 94: "weird date 2", 93: "07-09-23, 11:26 PM"}
    fake = DatedSite([[120, 118, 117] + list(range(60, 46, -1))], texts)
    base = cyc(env, fake, 5)(lambda: None)
    assert [c[1] for c in fake.calls if c[0] == "thread"] == ["t-120"]                      # only the readable recent one (above the stored maximum)
    assert base["date_unreadable"] == 2 == base["catchup_undated"] and base["date_unreadable_samples"] == ["weird date 1", "(empty)"]
    fake.calls.clear()
    fake.pages = [[130, 95, 94, 93] + list(range(60, 50, -1))]
    out = cyc(env, fake, 5)(lambda: None)
    fetched = [c[1] for c in fake.calls if c[0] == "thread"]
    assert "t-130" in fetched and "t-95" in fetched and "t-94" not in fetched and "t-93" not in fetched      # t-95 'Yesterday' is recent (stage 2); the weird and the 2023 ones are not
    assert out["date_unreadable"] == 1 and out["stage2_fetched"] == ["t-95"]
    import json
    state = json.loads(checkpoints.get(conn, "watch_date_unreadable:w1"))
    assert sorted(state["ids"]) == ["t-117", "t-118", "t-94"] and "weird date 2" in state["samples"]


def test_the_session_summary_prints_the_unreadable_count(env):
    from tools import run_session
    conn, site, tmp = env
    checkpoints.set(conn, "watch_date_unreadable:w1", '{"ids": ["t-1", "t-2"], "samples": ["weird date 1"]}')
    checkpoints.set(conn, "session_baseline:w1", "0")
    numbers = run_session._db_numbers(str(tmp / "d.db"), "w1", 0)
    assert numbers["date_unreadable"] == 2 and numbers["date_samples"] == ["weird date 1"]


def test_noon_and_midnight_and_the_bounds_of_the_unreadable_record(env):
    from core.monitor_cycle import record_unreadable
    assert parse_forum_datetime("Today, 12:05 PM", NOW) == datetime(2026, 10, 25, 12, 5)
    assert parse_forum_datetime("Today, 12:05 AM", NOW) == datetime(2026, 10, 25, 0, 5)
    conn, site, tmp = env
    res = live_monitor.CycleResult()
    for i in range(1, 601):
        live_monitor.note_unreadable(res, ThreadRow(f"t-{i}", str(i), "u", "t", started_text="x\x1b[31m" + "y" * 100))
    live_monitor.note_unreadable(res, ThreadRow("t-1", "1", "u", "t", started_text="again"))       # the same id twice: counted once
    assert len(res.date_unreadable) == 600 and len(res.date_unreadable_samples) == 5
    assert all(len(x) <= 40 and "\x1b" not in x for x in res.date_unreadable_samples)
    record_unreadable(conn, "w9", res)
    import json
    state = json.loads(checkpoints.get(conn, "watch_date_unreadable:w9"))
    assert len(state["ids"]) == 500 and state["ids"][-1] == "t-600" and state["ids"][0] == "t-101"       # the newest 500, numerically
    assert live_monitor.row_age_days(ThreadRow("t-1", "1", "u", "t", started_at="2026-10-26 11:00:00"), NOW) is not None      # inside the one-day site-clock allowance
    assert live_monitor.row_age_days(ThreadRow("t-1", "1", "u", "t", started_at="2026-10-26 13:00:00"), NOW) is None            # more than a day ahead: unreadable
