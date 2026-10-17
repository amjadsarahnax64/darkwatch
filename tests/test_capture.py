"""capture_samples runs here only against the local mock (loopback) with strict block detection."""
import requests
import pytest

from core import block_detector
from tools import capture_samples as cap
from tools import sanitize_html

LIST = "/forumdisplay.php?fid=1"


def control(mock, **kw):
    requests.post(mock.base_url + "/__mock/control", json=kw, timeout=5)


@pytest.fixture
def capture(site, mock, tmp_path, monkeypatch):
    monkeypatch.setattr(cap, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(cap, "COUNT_FILE", tmp_path / "default_count.txt")
    (tmp_path / "default_count.txt").write_text("0")
    sent = []

    def go(**kw):
        return cap.run(mock.base_url, list_path=LIST, data_dir=site, notify=sent.append,
                       session_path=str(tmp_path / "sess.json"), fixture_dir=tmp_path / "fix", **kw)
    go.sent, go.fixtures, go.raw = sent, tmp_path / "fix", tmp_path / "raw"
    return go


def posts(mock):
    return [e for e in requests.get(mock.base_url + "/__mock/state").json()["log"] if e[0] == "POST"]


def test_capture_happy_path_sanitises_and_limits(capture, mock):
    saved = capture()
    assert set(saved) == {"login_page.html", "list_page.html", "thread_before_reply.html"}
    log = requests.get(mock.base_url + "/__mock/state").json()["log"]
    assert len([e for e in log if e[0] == "GET"]) <= cap.MAX_PAGES and len(posts(mock)) == 1
    assert not [e for e in log if ".png" in e[1]]  # no images fetched
    for path in saved.values():
        text = open(path, encoding="utf-8").read()
        assert "mockuser" not in text.lower() and "mock-credential-1" not in text and "tok-abc123" not in text
    assert "REDACTED" in open(saved["login_page.html"]).read()
    assert oct(capture.raw.stat().st_mode & 0o777) == "0o700"
    assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in capture.raw.glob("*.html"))


@pytest.mark.parametrize("mode", ["403", "429", "captcha", "cloudflare"])
def test_first_block_signal_stops_everything_no_retry(capture, mock, site, mode):
    control(mock, mode=mode)
    with pytest.raises(block_detector.BlockedError):
        capture()
    assert (site / "BLOCKED.flag").exists() and len(capture.sent) == 1
    # one page fetch only (a login redirect is followed inside it): no retry, no login POST
    assert len(requests.get(mock.base_url + "/__mock/state").json()["log"]) <= 2 and not posts(mock)


def test_twofactor_stops_without_retry(capture, mock):
    control(mock, mode="twofactor")
    with pytest.raises(cap.CaptureStop, match="two-factor"):
        capture()
    assert len(posts(mock)) == 1


def test_wrong_credentials_not_retried(capture, mock, monkeypatch):
    monkeypatch.setenv("SITE_PASSWORD", "wrong-value")
    with pytest.raises(cap.CaptureStop, match="not retried|NOT retried"):
        capture()
    assert len(posts(mock)) == 1


def test_total_cap_counts_blocked_and_failed_runs(capture, mock, site, tmp_path):
    control(mock, mode="403")
    with pytest.raises(block_detector.BlockedError):
        capture()
    assert int((tmp_path / "default_count.txt").read_text()) == 1  # the blocked request was counted
    (site / "BLOCKED.flag").unlink()
    (tmp_path / "default_count.txt").write_text("6")
    control(mock, mode="normal", reset_log=True)
    with pytest.raises(cap.CaptureStop, match="cap"):  # budget used up: no request goes out at all
        capture()
    assert requests.get(mock.base_url + "/__mock/state").json()["log"] == []


def test_page_cap_inside_one_run(capture, mock, monkeypatch, tmp_path):
    monkeypatch.setattr(cap, "MAX_PAGES", 3)
    with pytest.raises(cap.CaptureStop, match="cap"):
        capture()


def test_preconditions(tmp_path):
    with pytest.raises(cap.CaptureStop, match="site lock"):
        cap.check_preconditions(lock_file=tmp_path / "none", ws=tmp_path, data_dir=tmp_path)
    lock = tmp_path / "info"
    lock.write_text("holder=claude\n")
    (tmp_path / "build_x" / "data").mkdir(parents=True)
    (tmp_path / "build_x" / "data" / "BLOCKED.flag").write_text("x")
    with pytest.raises(cap.CaptureStop, match="BLOCKED.flag"):
        cap.check_preconditions(lock_file=lock, ws=tmp_path, data_dir=tmp_path)


def test_dry_run_makes_no_network_call(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["capture_samples.py"])
    monkeypatch.setattr(cap.fetch, "fetch_page", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    assert cap.main() == 0
    assert "dry run" in capsys.readouterr().out


def test_sanitizer_scan():
    html = "<input type='hidden' name='my_post_key' value='SECRETKEY99'><p>hello bob</p>"
    clean = sanitize_html.sanitize(html, username="bob", own_host="x.example")
    assert not sanitize_html.leftover_secrets(clean, ["bob", "SECRETKEY99"])


def test_extra_thread_uses_session_counts_and_stops_on_block(capture, mock, site, tmp_path, monkeypatch):
    cap_count = tmp_path / "count.txt"
    saved = capture()
    assert saved
    # a real-structure list page stands in for the saved raw list page
    raw_list = tmp_path / "list_real_like.html"
    raw_list.write_text("<table><tr class='inline_row'><td><span class='rf_tprefix'>DATABASE</span>"
                        "<span id='tid_100'><a href='/showthread.php?tid=7'>x</a></span></td></tr></table>")
    cap_count.write_text("5")
    out = cap.run_extra_thread(mock.base_url, data_dir=site, notify=capture.sent.append, session_path=str(tmp_path / "sess.json"),
                               fixture_dir=tmp_path / "fix2", count_file=cap_count, list_raw=raw_list)
    assert "thread_leak_unlock.html" in out and cap_count.read_text() == "6"
    with pytest.raises(cap.CaptureStop, match="cap"):  # the 7th request is refused before any network call
        cap.run_extra_thread(mock.base_url, data_dir=site, session_path=str(tmp_path / "sess.json"),
                             count_file=cap_count, list_raw=raw_list)
    control(mock, mode="403")
    cap_count.write_text("5")
    with pytest.raises(block_detector.BlockedError):
        cap.run_extra_thread(mock.base_url, data_dir=site, notify=capture.sent.append, session_path=str(tmp_path / "sess.json"),
                             count_file=cap_count, list_raw=raw_list)
    assert (site / "BLOCKED.flag").exists()
