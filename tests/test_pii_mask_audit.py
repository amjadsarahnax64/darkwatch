"""Audit fixes of D-097 (D-099): hostile-input timing, more credential formats, wider header names, NUL collision, dob in prose, CSV formula injection."""
import csv
import time

import pytest

from core.pii_mask import mask


@pytest.mark.parametrize("hostile", ["a" * 600000, "a@" * 200000, "1 " * 200000, "a@b.com," * 80000, "a.b" * 200000, "x@y.z " * 100000, "1990-01-01 " * 50000 + "a@b.com"])
def test_hostile_inputs_are_masked_in_linear_time(hostile):
    start = time.time()
    mask(hostile)
    assert time.time() - start < 5


@pytest.mark.parametrize("text,secret", [
    ("INSERT INTO u VALUES (1,'a@b.com','Hunter2!','1990-01-02');", "Hunter2"),
    ("INSERT INTO u VALUES (1,'a@b.com', 'Hunter2!');", "Hunter2"),
    ('{"email":"a@b.com","password":"Hunter2!"}', "Hunter2"),
    ('{"user":"x","pw":"Hunter2!"}', "Hunter2"),
    ("a@b.com Hunter2!", "Hunter2"),
    ("a@b.com : Hunter2!", "Hunter2"),
    ("a@b.com | Hunter2!", "Hunter2"),
    ("a@b.com\tHunter2!", "Hunter2"),
    ("a@b.com:Hunter2!", "Hunter2"),
    ('a@b.com,"Hunt,er2!",x', "Hunt"),
    ("user,password\nbob,Hunter2!", "Hunter2"),
    ("Passcode,Name\nHunter2!,bob", "Hunter2"),
    ("user_password;login\nHunter2!;bob", "Hunter2"),
    ("كلمة المرور: Hunter2!", "Hunter2"),
    ("passwort=Hunter2!", "Hunter2"),
])
def test_credential_formats_are_masked(text, secret):
    out = mask(text)
    assert secret not in out and mask(out) == out


@pytest.mark.parametrize("text,secret", [
    ("dob: 1990-03-12", "1990"), ("born 02 Jan 1990", "1990"), ("Date of birth: 02/01/1990", "1990"), ("DOB=March 5, 1990", "1990"),
    ("a@b.com,x,02 Jan 1990", "1990"), ("bday,name\n1990-03-12,bob", "1990-03"),
])
def test_dates_of_birth_are_masked_in_prose_and_month_names(text, secret):
    assert secret not in mask(text)


def test_ordinary_prose_and_versions_stay_readable():
    for t in ["contact a@b.com, thanks", "Middle East Bank", "released 2024-05-01 10:22:03 v1.2.3.4", "see you at 10:55:19"]:
        out = mask(t)
        assert "thanks" in out or "Middle East" in out or "2024-05-01 10:22:03" in out or "10:55:19" in out
    assert "v1.2.3.4" in mask("version v1.2.3.4")


def test_a_nul_placeholder_in_the_input_cannot_crash_or_leak():
    assert "12/01/2020" in mask("a\x000\x00b 12/01/2020 x") and "\x00" not in mask("a\x007\x00b 12/01/2020")


def test_export_neutralises_spreadsheet_formulas(tmp_path):
    import sqlite3
    from tools import export_leaks
    db = tmp_path / "d.db"
    c = sqlite3.connect(db)
    c.executescript("CREATE TABLE leaks (id INTEGER, external_id, title, actor, published_at, origin, hidden_content_status, reply_layer, description);"
                    "CREATE TABLE leak_analysis (id INTEGER, leak_id, analyzed_at, geo_classification, category, severity_score, summary);"
                    "INSERT INTO leaks VALUES (1,'e','=HYPERLINK(\"http://x\")','+cmd','2026','live','none','', '@SUM(1)');")
    c.commit(); c.close()
    out = tmp_path / "o.csv"
    export_leaks.main(["--db", str(db), "--out", str(out)])
    row = next(csv.DictReader(open(out, newline="")))
    assert row["title"].startswith("'=") and row["actor"].startswith("'+") and row["text_sample"].startswith("'@")
