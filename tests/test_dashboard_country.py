"""D-110: the 'geo' column was easy to misread as the victim's country. The list and detail pages show the victim COUNTRY (analysis `countries`) as its own column and the old geo label is
'Palestine relevance' (palestine / israel_only / ambiguous / not_applicable) with a one-line tooltip. Real HTTP against a real server on a temp database."""
import json

import pytest
import requests
from bs4 import BeautifulSoup

from core import db, dedup
from dashboard import server
from dashboard.app import PALESTINE_RELEVANCE_TIP, countries_text


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    base = tmp_path_factory.mktemp("country")
    path = base / "c.db"
    db.init_db(path)
    c = db.connect(path)
    site = dedup.ensure_site(c)
    ids = {}
    cases = (("peru", "not_applicable", json.dumps(["Peru", "Argentina"])), ("pal", "palestine", json.dumps([])), ("xss", "ambiguous", json.dumps(["<script>alert(1)</script>"])),
             ("none", "israel_only", None), ("noanalysis", None, None), ("pii", "not_applicable", json.dumps(["mail victim@example.com"])))
    for n, (name, geo_label, countries) in enumerate(cases):
        c.execute("INSERT INTO raw_leaks (source_post_id, title_raw) VALUES (?, ?)", (f"t-{n}", name))
        raw_id = c.execute("SELECT id FROM raw_leaks WHERE source_post_id = ?", (f"t-{n}",)).fetchone()[0]
        lid = c.execute("INSERT INTO leaks (site_id, external_id, raw_leak_id, title, description, actor, raw_url, hidden_content_status, origin, published_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (site, f"t-{n}", raw_id, f"leak {name}", "body", "actor", "http://x/", "pending", "live", "2026-01-01 00:00:00")).lastrowid
        ids[name] = lid
        if geo_label:
            c.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, severity_score, geo_classification, palestine_confidence, israel_signal_flag, summary, countries, analyzed_at) "
                      "VALUES (?, 'preliminary', 'data_leak', 5, ?, 0.9, 0, 's', ?, '2026-01-02 00:00:00')", (lid, geo_label, countries))
    c.commit()
    c.close()
    return path, base, ids


@pytest.fixture(scope="module")
def dash(world):
    path, base, _ = world
    with server.RunningDashboard(path, base, port=0) as d:
        yield d


def get(dash, path):
    resp = requests.get(dash.url + path, timeout=10)
    assert resp.status_code == 200
    return resp.text


def test_countries_text_formats_the_analysis_field():
    assert countries_text('["Peru", "Argentina"]') == "Peru, Argentina"
    assert countries_text(["Peru"]) == "Peru" and countries_text("Peru") == "Peru"
    assert countries_text(None) == "-" and countries_text("") == "-" and countries_text("[]") == "-" and countries_text('[null, "", "  "]') == "-"
    assert countries_text('["a","b","c","d","e","f","g","h"]').count(",") == 5                       # at most 6 names
    assert len(countries_text(json.dumps(["x" * 500]))) == 60
    assert countries_text('{"not": "a list"}') != "" and countries_text("{broken") == "{broken"
    assert "line1 line2" in countries_text('["line1\\n line2"]')


def test_the_leaks_list_has_a_victim_country_column_and_the_renamed_relevance_column(dash):
    soup = BeautifulSoup(get(dash, "/leaks"), "html.parser")
    heads = {th.get_text(strip=True): th for th in soup.find_all("th")}
    assert "geo" not in heads and "Palestine relevance" in heads and "Victim country" in heads
    assert "NOT the country of the victim" in heads["Palestine relevance"]["title"] and heads["Palestine relevance"]["title"] == PALESTINE_RELEVANCE_TIP
    names = [th.get_text(strip=True) for th in soup.find_all("th")]
    assert names.index("Victim country") == names.index("Palestine relevance") + 1
    rows = {tr.find_all("td")[1].get_text(strip=True): [td.get_text(strip=True) for td in tr.find_all("td")] for tr in soup.find_all("tr")[1:] if len(tr.find_all("td")) > 5}
    idx = names.index("Victim country")
    assert rows["leak peru"][idx] == "Peru, Argentina" and rows["leak peru"][idx - 1] == "not_applicable"
    assert rows["leak pal"][idx] == "-" and rows["leak none"][idx] == "-" and rows["leak noanalysis"][idx] == "-" and rows["leak noanalysis"][idx - 1] == "-"
    assert "any Palestine relevance" in soup.find("select", {"name": "geo"}).get_text()


def test_a_country_text_is_escaped_never_markup(dash):
    html = get(dash, "/leaks")
    soup = BeautifulSoup(html, "html.parser")
    assert not soup.find_all("script") and "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_the_geo_filter_still_works_under_its_new_label(dash):
    soup = BeautifulSoup(get(dash, "/leaks?geo=palestine"), "html.parser")
    titles = [tr.find_all("td")[1].get_text(strip=True) for tr in soup.find_all("tr")[1:] if len(tr.find_all("td")) > 5]
    assert titles == ["leak pal"]


def test_the_detail_page_shows_the_country_on_its_own_row_and_the_relevance_label(dash, world):
    _, _, ids = world
    soup = BeautifulSoup(get(dash, f"/leaks/{ids['peru']}"), "html.parser")
    cells = {tr.find_all("td")[0].get_text(strip=True): tr for tr in soup.find_all("tr") if len(tr.find_all("td")) == 2}
    assert "geo" not in cells and "Palestine relevance" in cells and "Victim country" in cells
    assert cells["Victim country"].find_all("td")[1].get_text(strip=True) == "Peru, Argentina"
    assert cells["Palestine relevance"].find_all("td")[0]["title"] == PALESTINE_RELEVANCE_TIP and cells["Palestine relevance"].find_all("td")[1].get_text().startswith("not_applicable")
    assert "Peru" not in cells["companies / data types"].get_text()                                    # the country moved out of the companies row
    soup = BeautifulSoup(get(dash, f"/leaks/{ids['none']}"), "html.parser")
    assert [tr for tr in soup.find_all("tr") if tr.find_all("td") and tr.find_all("td")[0].get_text(strip=True) == "Victim country"][0].find_all("td")[1].get_text(strip=True) == "-"


def test_personal_data_in_a_country_value_is_masked_like_every_other_analysis_text(dash, world):
    _, _, ids = world
    page = get(dash, "/leaks")
    assert "victim@example.com" not in page and "v***@e***.com" in page
    assert "victim@example.com" not in get(dash, f"/leaks/{ids['pii']}")


def test_the_latest_analysis_decides_the_country_and_the_header_tooltip_exists(dash, world):
    import sqlite3
    path, _, ids = world
    c = sqlite3.connect(path)
    c.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, severity_score, geo_classification, palestine_confidence, israel_signal_flag, summary, countries, analyzed_at) "
              "VALUES (?, 'full', 'data_leak', 5, 'not_applicable', 0.1, 0, 's', ?, '2026-02-01 00:00:00')", (ids["none"], json.dumps(["Chile"])))
    c.commit()
    c.close()
    soup = BeautifulSoup(get(dash, "/leaks"), "html.parser")
    names = [th.get_text(strip=True) for th in soup.find_all("th")]
    rows = {tr.find_all("td")[1].get_text(strip=True): [td.get_text(strip=True) for td in tr.find_all("td")] for tr in soup.find_all("tr")[1:] if len(tr.find_all("td")) > 5}
    assert rows["leak none"][names.index("Victim country")] == "Chile"                  # the newer 'full' analysis wins over the older NULL one
    th = [t for t in soup.find_all("th") if t.get_text(strip=True) == "Victim country"][0]
    assert "country" in th["title"] and "victim" in th["title"]


# ---------------------------------------------------------------- the Urgent and Alerts pages carry the same two columns, same masking / escaping (owner 2026-10-26)
@pytest.fixture(scope="module")
def world2(tmp_path_factory):
    base = tmp_path_factory.mktemp("country2")
    path = base / "c2.db"
    db.init_db(path)
    c = db.connect(path)
    site = dedup.ensure_site(c)
    ids = {}
    for n, (name, geo_label, countries) in enumerate((("p1", "palestine", ["Peru"]), ("i1", "israel_only", ["Argentina"]), ("p3", "palestine", ["mail a@b.com", "<script>x</script>"]), ("p4", "palestine", None))):
        c.execute("INSERT INTO raw_leaks (source_post_id, title_raw) VALUES (?, ?)", (f"t-{n}", name))
        raw_id = c.execute("SELECT id FROM raw_leaks WHERE source_post_id = ?", (f"t-{n}",)).fetchone()[0]
        lid = c.execute("INSERT INTO leaks (site_id, external_id, raw_leak_id, title, description, actor, raw_url, hidden_content_status, origin, published_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (site, f"t-{n}", raw_id, f"leak {name}", "body", "actor", "http://x/", "pending", "live", "2026-01-01 00:00:00")).lastrowid
        ids[name] = lid
        c.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, severity_score, geo_classification, palestine_confidence, israel_signal_flag, summary, countries, analyzed_at) "
                  "VALUES (?, 'preliminary', 'data_leak', 5, ?, 0.9, 0, 's', ?, '2026-01-02 00:00:00')", (lid, geo_label, json.dumps(countries) if countries is not None else None))
        if geo_label == "palestine":
            c.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (?, 'palestine_leak', 'critical', ?, '2026-01-06')", (lid, f"Palestinian leak detected: {name}"))
    c.execute("INSERT INTO alerts (leak_id, alert_type, severity, message, created_at) VALUES (NULL, 'system_block', 'critical', 'sys', '2026-01-07')")
    c.commit()
    c.close()
    return path, base, ids


@pytest.fixture(scope="module")
def dash2(world2):
    path, base, _ = world2
    with server.RunningDashboard(path, base, port=0) as d:
        yield d


def _rows(html, section_id):
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find(id=section_id).find("table")
    names = [th.get_text(strip=True) for th in table.find_all("th")]
    rows = {}
    for tr in table.find_all("tr")[1:]:
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        rows[tds[1]] = dict(zip(names, tds))
    return names, rows, table


def test_the_urgent_page_shows_relevance_and_victim_country_masked_and_escaped(dash2):
    html = get(dash2, "/urgent")
    names, pal, table = _rows(html, "palestine-section")
    assert "Palestine relevance" in names and "Victim country" in names and names.index("Victim country") == names.index("Palestine relevance") + 1
    assert [th["title"] for th in table.find_all("th") if th.get_text(strip=True) == "Palestine relevance"] == [PALESTINE_RELEVANCE_TIP]
    assert pal["leak p1"]["Palestine relevance"] == "palestine" and pal["leak p1"]["Victim country"] == "Peru" and pal["leak p4"]["Victim country"] == "-"
    assert "a@b.com" not in html and "a***@b***.com" in pal["leak p3"]["Victim country"]
    assert "&lt;script&gt;x&lt;/script&gt;" in html and not BeautifulSoup(html, "html.parser").find_all("script")
    _, isr, _ = _rows(html, "israel-only-section")
    assert isr["leak i1"]["Palestine relevance"] == "israel_only" and isr["leak i1"]["Victim country"] == "Argentina"


def test_the_alerts_page_shows_them_for_palestine_alerts_and_leaves_the_system_table_alone(dash2):
    html = get(dash2, "/alerts")
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find(id="palestine-alerts").find("table")
    names = [th.get_text(strip=True) for th in table.find_all("th")]
    assert names.index("Palestine relevance") == names.index("leak") + 1 and names.index("Victim country") == names.index("leak") + 2
    rows = {}
    for tr in table.find_all("tr")[1:]:
        tds = [td.get_text(strip=True) for td in tr.find_all("td")]
        rows[tds[names.index("leak")]] = dict(zip(names, tds))
    assert rows["leak p1"]["Palestine relevance"] == "palestine" and rows["leak p1"]["Victim country"] == "Peru" and rows["leak p4"]["Victim country"] == "-"
    assert "a@b.com" not in html and "&lt;script&gt;x&lt;/script&gt;" in html and not soup.find_all("script")
    system = [th.get_text(strip=True) for th in soup.find(id="system-alerts").find("table").find_all("th")]
    assert "Victim country" not in system and "Palestine relevance" not in system                 # system alerts have no leak
    assert "sys" in html
