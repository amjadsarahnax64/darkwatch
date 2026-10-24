"""D-097: a SYNTHETIC post with the exact SHAPE of the owner's leak 8 (a SQL-dump header naming Email_Id / password, quoted fields that contain commas, a "Data:" label between the header
and the rows, rows with an e-mail followed by a plaintext password, numeric and symbol passwords, IPv4 addresses, dates of birth, timestamps, a CSV tail glued to a URL) - no real value
is in this file. Asserts no password, IP or date of birth survives, on the dashboard AND in tools/export_leaks.py."""
import csv

import pytest

from core import db, dedup, pii_mask

HEADER = "1,name,image,0,Email_Id,password,referal_code,my_referal_code,level1,InActive,Address,current_address,pincode,zone,dob,created_at,login_ip,website"
ROWS = [
    '101,Sam Doe,,9990001111,sam.doe@example.org,Zq9x#Sample1,,SAMDOE1,0,0,"12 Main Rd, Block B",,411001,west,1994-03-27,2026-10-24 10:55:19,203.0.113.7,https://example.org/a',
    '102,Lee Ann,,9990002222,lee22@example.net,9990002222,,LEE22,0,0,"Shop 4, Old Town, Lane 2",,411002,east,1991-01-05,2026-10-24 10:56:19,198.51.100.20,https://example.org/b',
    '103,Ravi K,https://example.org/img/ravi.jpg,9990003333,ravi.k@example.com,s@mple2525,,RAVIK,0,0,"Flat 9",,411003,north,1988-12-30,2026-10-24 11:01:00,203.0.113.99,',
    '104,Mia P,,9990004444,mia.p@example.org,plainword,,MIAP,1,0,"Corner shop, Market",,411004,south,2000-07-14,2026-10-24 11:02:30,192.0.2.45,',
    '105,Omar S,,9990005555,omar_s@example.net,Passw0rd!!,,OMARS,0,1,"7 River St",,411005,west,1979-02-02,2026-10-24 11:03:00,203.0.113.1,',
    '106,Nia T,,9990006666,nia.t@example.com,Tr0ub4dor&3,,NIAT,0,0,"Hill Rd, No 3",,411006,east,1999-09-09,2026-10-24 11:04:00,198.51.100.77,',
    '107,Kim L,,9990007777,kim.l@example.org,12345678,,KIML,0,0,"Lake View",,411007,north,1985-05-21,2026-10-24 11:05:00,192.0.2.200,',
    '108,Zed Q,,9990008888,zed.q@example.net,qwerty_Zed1,,ZEDQ,0,0,"Station Rd",,411008,south,1993-11-11,2026-10-24 11:06:00,203.0.113.250,',
]
EXTRA = ["https://example.org/mobile/images/birthday_wish.jpg,,,2018-09-27", "https://example.org/images/user_profile/9990001111_2019-06-19.png,9990001111,someuser",
         "Server note: version 2.4.1.7 released, uptime 10:55:19, build v1.2.3.4"]
SAMPLE = "Sample of a customer database (synthetic)\nTable users:\n" + HEADER + "\nData:\n" + "\n".join(ROWS) + "\n" + "\n".join(EXTRA)
PASSWORDS = ["Zq9x#Sample1", "s@mple2525", "plainword", "Passw0rd!!", "Tr0ub4dor&3", "qwerty_Zed1", "12345678"]
IPS = ["203.0.113.7", "198.51.100.20", "203.0.113.99", "192.0.2.45", "203.0.113.1", "198.51.100.77", "192.0.2.200", "203.0.113.250"]
DOBS = ["1994-03-27", "1991-01-05", "1988-12-30", "2000-07-14", "1979-02-02", "1999-09-09", "1985-05-21", "1993-11-11"]
EMAIL_LOCALS = ["sam.doe", "lee22", "ravi.k", "mia.p", "omar_s", "nia.t", "kim.l", "zed.q"]
KEPT = ["2026-10-24 10:55:19", "2026-10-24 11:06:00", "v1.2.3.4", "2.4.1.7", "uptime 10:55:19", "Pune" if False else "west", "411001"]


def assert_masked(text):
    for group in (PASSWORDS, IPS, DOBS, EMAIL_LOCALS):
        for secret in group:
            assert secret not in text, f"{secret!r} survived the masking"
    assert "9990001111" not in text and "9990008888" not in text                      # the phone numbers
    for kept in ("2026-10-24 10:55:19", "2026-10-24 11:06:00", "v1.2.3.4", "uptime 10:55:19", "411001", "west"):
        assert kept in text, f"{kept!r} should be kept"                                  # timestamps, versions, pincodes, zones are not personal data


def test_the_function_masks_the_whole_sample_and_is_idempotent():
    masked = pii_mask.mask(SAMPLE)
    assert_masked(masked)
    assert pii_mask.mask(masked) == masked
    assert HEADER in masked                                                              # the header line (column names) is kept
    assert "[ip]" in masked and "s***@e***.org" in masked
    assert "https://example.org/mobile/images/birthday_wish.jpg,,,2018-09-27" in masked          # a date outside a password / dob column or an e-mail row is not personal data


@pytest.mark.parametrize("line,secret", [
    ("jane@example.org,Abhi1234#,", "Abhi1234#"), ("jane@example.org;Secret!9;x", "Secret!9"), ("jane@example.org:Secret!9", "Secret!9"), ("jane@example.org|Secret!9|1", "Secret!9"),
    ("a,b,jane@example.org,m@yur2525,", "m@yur2525"), ("jane@example.org,djboyabhi,", "djboyabhi"),
])
def test_the_field_right_after_an_email_is_masked_in_every_delimiter_style(line, secret):
    out = pii_mask.mask(line)
    assert secret not in out and "jane" not in out


def test_a_password_column_is_masked_only_in_its_own_block():
    text = "id,user,password,note\n1,a,Secret1,hello\n2,b,Secret2,world\n\nid,user,city\n3,c,Paris\n"
    out = pii_mask.mask(text)
    assert "Secret1" not in out and "Secret2" not in out and "Paris" in out and "hello" in out
    assert "id,user,city" in out


def test_ipv4_and_ipv6_are_masked_but_clock_times_and_versions_are_not():
    out = pii_mask.mask("a 157.44.26.130 b 10.0.0.1 c 2001:db8::1 d fe80::1ff:fe23:4567:890a e 10:55:19 f v1.2.3.4 g version 5.6.7.8 h 12:30:45")
    for gone in ("157.44.26.130", "10.0.0.1", "2001:db8::1", "fe80::"):
        assert gone not in out
    for kept in ("10:55:19", "v1.2.3.4", "version 5.6.7.8", "12:30:45"):
        assert kept in out


def test_a_date_in_a_row_with_an_email_is_masked_but_a_timestamp_is_not():
    out = pii_mask.mask("bob@example.org,1990-04-05,created 2026-10-24 10:55:19")
    assert "1990-04-05" not in out and "2026-10-24 10:55:19" in out


# ---- the dashboard and the export on the same sample
@pytest.fixture
def leak8(tmp_path):
    path = tmp_path / "l8.db"
    db.init_db(path)
    conn = db.connect(path)
    lid = conn.execute("INSERT INTO leaks (site_id, external_id, title, description, origin, published_at) VALUES (?,?,?,?,?,?)",
                       (dedup.ensure_site(conn), "t-22820", "Pharmacy database (synthetic)", SAMPLE, "live", "2025-08-09 14:18:00")).lastrowid
    conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, geo_classification, summary, evidence, analyzed_at, model_used) VALUES (?, 'preliminary', 'data_leak', "
                 "'not_applicable', 'rows of customers', ?, '2026-01-01', 'm')", (lid, "sam.doe@example.org,Zq9x#Sample1,"))
    conn.commit()
    return tmp_path, lid


def test_the_dashboard_leaves_no_password_ip_or_birth_date(leak8):
    from dashboard.app import create_app
    tmp, lid = leak8
    client = create_app(db_path=str(tmp / "l8.db"), data_dir=str(tmp)).test_client()
    for url in (f"/leaks/{lid}", "/leaks", "/attention", "/urgent"):
        page = client.get(url).get_data(as_text=True)
        for group in (PASSWORDS, IPS, DOBS, EMAIL_LOCALS):
            for secret in group:
                assert secret not in page, (url, secret)
    detail = client.get(f"/leaks/{lid}").get_data(as_text=True)
    assert "2026-10-24 10:55:19" in detail and "[ip]" in detail
    raw = client.get(f"/leaks/{lid}?raw=1").get_data(as_text=True)
    assert "Zq9x#Sample1" in raw or "Zq9x#amp;" in raw or "Sample1" in raw                  # the raw view is the owner's explicit choice


def test_the_export_leaves_no_password_ip_or_birth_date(leak8):
    from tools import export_leaks
    tmp, lid = leak8
    out = tmp / "e.csv"
    assert export_leaks.main(["--db", str(tmp / "l8.db"), "--out", str(out)]) == 0
    text = out.read_text()
    for group in (PASSWORDS, IPS, DOBS, EMAIL_LOCALS):
        for secret in group:
            assert secret not in text, secret
    assert list(csv.DictReader(open(out)))[0]["external_id"] == "t-22820"
    raw = tmp / "raw.csv"
    export_leaks.main(["--db", str(tmp / "l8.db"), "--out", str(raw), "--raw"])
    assert "Zq9x#Sample1" in raw.read_text()
