"""D-070: tools/evaluate.py is read-only, labels the data kind, and never invents a metric."""
import hashlib
import json

import pytest

from core import db
from tools import evaluate


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def dbfile(tmp_path):
    path = tmp_path / "d.db"
    db.init_db(path)
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO sites (id, name) VALUES (1,'mock')")
        for i, (geo, flag) in enumerate([("palestine", 1), ("palestine", 1), ("israel_only", 0), ("not_applicable", 0), ("palestine", 1)], start=1):
            conn.execute("INSERT INTO raw_leaks (id, source_post_id, url) VALUES (?, ?, ?)", (i, f"p{i}", f"http://127.0.0.1:8765/Thread-{i}"))
            conn.execute("INSERT INTO leaks (id, site_id, external_id, title, raw_url, first_seen_at) VALUES (?,1,?,?,?, '2026-10-01 10:00:00')",
                         (i, f"p{i}", f"t{i}", f"http://127.0.0.1:8765/Thread-{i}"))
            conn.execute("INSERT INTO leak_analysis (leak_id, pass_type, geo_classification, palestine_flag, model_used, analyzed_at, needs_reanalysis) "
                         "VALUES (?, 'full', ?, ?, ?, ?, ?)", (i, geo, flag, "primary" if i != 5 else "fallback", f"2026-10-01 10:00:{10 * i:02d}", 1 if i == 5 else 0))
    conn.close()
    return path


def labels(tmp_path, rows):
    path = tmp_path / "labels.csv"
    path.write_text("leak_id,expected_palestine\n" + "\n".join(f"{a},{b}" for a, b in rows) + "\n")
    return path


def test_metrics_from_labels_and_the_source_file_is_untouched(dbfile, tmp_path):
    before = sha(dbfile)
    rep = evaluate.evaluate(dbfile, "synthetic", labels(tmp_path, [(1, 1), (2, 1), (3, 0), (4, 0), (5, 0)]))
    det = rep["detection"]
    assert (det["tp"], det["fp"], det["fn"], det["tn"]) == (2, 1, 0, 2)
    assert det["precision"] == round(2 / 3, 4) and det["recall"] == 1.0
    assert "too small" in det["warning"]                                   # 5 labelled leaks: never quotable
    assert rep["degraded"]["text_degraded"] == {"needs_reanalysis": 1, "of": 5, "share": 0.2}
    assert rep["counts"]["latest_analysis_by_geo"]["palestine"] == 3
    assert rep["latency"]["n"] == 5 and rep["latency"]["max"] == 50.0
    assert sha(dbfile) == before                                           # read-only: the input bytes did not change
    assert not list(dbfile.parent.glob("*-wal")) or sha(dbfile) == before


def test_without_labels_precision_is_not_computable_not_a_default(dbfile):
    rep = evaluate.evaluate(dbfile, "mock")
    assert rep["detection"]["status"] == "NOT COMPUTABLE" and "precision" not in rep["detection"]


def test_bad_label_rows_are_counted_not_guessed(dbfile, tmp_path):
    path = tmp_path / "l.csv"
    path.write_text("leak_id,expected_palestine\n1,1\nx,1\n2,maybe\n3,2\n")
    det = evaluate.evaluate(dbfile, "synthetic", path)["detection"]
    assert det["n_labelled_and_analysed"] == 1 and det["bad_label_rows"] == 3


def test_banner_names_the_data_kind_and_a_host_mismatch_is_warned(dbfile):
    text = evaluate.render(evaluate.evaluate(dbfile, "real"))
    assert "DATA KIND: REAL" in text and "WARNING: declared REAL but every raw_leaks host is loopback" in text
    text = evaluate.render(evaluate.evaluate(dbfile, "synthetic"))
    assert "DATA KIND: SYNTHETIC" in text and "cannot be quoted as a result on real leaks" in text


def test_the_kind_is_required(dbfile, capsys):
    with pytest.raises(SystemExit):
        evaluate.main(["--db", str(dbfile)])


def test_an_old_schema_without_needs_reanalysis_says_so(dbfile, tmp_path):
    import sqlite3
    old = tmp_path / "old.db"
    old.write_bytes(dbfile.read_bytes())
    conn = sqlite3.connect(old)
    conn.execute("ALTER TABLE leak_analysis DROP COLUMN needs_reanalysis")
    conn.commit(); conn.close()
    rep = evaluate.evaluate(old, "synthetic")
    assert rep["degraded"]["text_degraded"]["status"] == "NOT COMPUTABLE"


def test_json_output_and_the_results_csv_does_not_call_model_calls_real_data(dbfile, tmp_path, capsys):
    results = tmp_path / "results.csv"
    results.write_text("item_id,pass\nimage:0,PASS\nreal:1,FAIL\n")
    assert evaluate.main(["--db", str(dbfile), "--source-kind", "synthetic", "--results-csv", str(results), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["source_kind"] == "synthetic" and any("SYNTHETIC images" in k for k in out["synthetic_results_csv"])
