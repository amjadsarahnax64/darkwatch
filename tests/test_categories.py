"""D-092 proposal: category normalisation is deterministic, total and read-only."""
import sqlite3

import pytest

from core import categories, db
from tools import normalize_categories


@pytest.mark.parametrize("raw,expected", [
    ("data leak", "data_leak"), ("data_leak", "data_leak"), ("Data-Leak", "data_leak"), ("data breach", "data_breach"), ("data_broker_leak", "data_broker"),
    ("educational_data_leak", "educational_data"), ("financial_data_leak", "financial_data"), ("identity documents", "identity_documents"),
    ("service_advertisement", "service_advertisement"), ("hidden content only", "hidden_content_only"), ("credential stuffing combolist", "credentials"),
    ("patient records", "healthcare_data"), ("", "other"), (None, "other"), ("zzz", "other"), ("   ", "other"),
])
def test_known_variants_map_to_one_canonical_value(raw, expected):
    assert categories.normalize(raw) == expected and categories.normalize(raw) in categories.CATEGORIES


def test_every_output_is_in_the_closed_list_and_idempotent():
    for raw in ["data leak", "x", "Breach of a bank", "ad for a service", "STUDENT database", "Some Random Words", "123"]:
        once = categories.normalize(raw)
        assert once in categories.CATEGORIES and categories.normalize(once) == once


def test_the_tool_prints_the_mapping_and_writes_nothing(tmp_path, capsys):
    path = tmp_path / "c.db"
    db.init_db(path)
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO sites (id, name) VALUES (1, 's')")
        for i, cat in enumerate(["data leak", "data_leak", "data_broker_leak"]):
            conn.execute("INSERT INTO leaks (id, site_id, external_id) VALUES (?, 1, ?)", (i + 1, f"t{i}"))
            conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, category, analyzed_at) VALUES (?, 'preliminary', ?, '2026-01-01')", (i + 1, cat))
    conn.close()
    assert normalize_categories.main(["--db", str(path)]) == 0
    out = capsys.readouterr().out
    assert "distinct before: 3  after: 2" in out and "DRY RUN ONLY" in out and "data_broker_leak" in out
    assert [r[0] for r in sqlite3.connect(path).execute("SELECT DISTINCT category FROM leak_analysis ORDER BY 1")] == ["data leak", "data_broker_leak", "data_leak"]


@pytest.mark.parametrize("raw,expected", [("discard_pile", "other"), ("customer_service_data", "personal_data"), ("card_dump", "financial_data"), ("id_card_scans", "identity_documents"), ("leads_list", "data_broker")])
def test_keywords_match_whole_words_not_substrings(raw, expected):
    assert categories.normalize(raw) == expected
