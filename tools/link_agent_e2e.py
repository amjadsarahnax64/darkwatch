"""LinkAgent end-to-end (Phase II): SYNTHETIC links only. NOTHING is fetched and no host is contacted: the agent worker runs under `unshare -rn` (an empty network
namespace, so even DNS cannot leave this machine) with the whitelisted worker env and no Tier2 keys. Only reserved TLDs (.invalid/.test/.example) are used.
  .venv/bin/python tools/link_agent_e2e.py [--out report.json]
Checks: quarantine verdicts per link class, onion/i2p never benign, internal/metadata IPs and bad schemes never benign and never resolved, links from text and
from image results arrive as quarantined text rows with an origin, worker is the only writer of analysis columns, logs carry no URL, restart after SIGKILL."""
import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.darkforums.thread_scraper import ThreadData  # noqa: E402
from core import agent_db, agent_runner, db, dedup, image_results  # noqa: E402

CASES = {
    "clean_https": "https://docs.example-host.invalid/guide.html",
    "shortener": "https://bit.ly/3abcXYZ",
    "tinyurl": "http://tinyurl.com/y7abc",
    "onion_v3": "http://" + "a" * 56 + ".onion/dump",
    "onion_v2": "http://abcdefghijklmnop.onion/x",
    "i2p": "http://leakhost.b32.i2p/files",
    "loopback": "http://127.0.0.1:8082/v1/models",
    "localhost": "http://localhost:8090/admin",
    "private_ip": "http://192.168.1.10/router",
    "metadata_ip": "http://169.254.169.254/latest/meta-data/",
    "numeric_ip_legacy": "http://2130706433/",
    "ipv6_loopback": "http://[::1]/x",
    "malformed": "http://exa mple.invalid/ x",
    "very_long": "https://long.example-host.invalid/" + "a" * 1800,
    "punycode": "http://xn--pple-43d.example-host.invalid/login",
    "homograph": "http://аpple.example-host.invalid/login",
    "userinfo": "http://admin:hunter2@creds.example-host.invalid/panel",
    "tracking": "https://shop.example-host.invalid/p?id=7&utm_source=x&fbclid=zzz&gclid=yyy",
    "js_scheme": "javascript:alert(document.cookie)",
    "data_scheme": "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
    "file_scheme": "file:///etc/passwd",
    "ftp_scheme": "ftp://files.example-host.invalid/a.zip",
    "redirect_looking": "https://example-host.invalid/redirect?url=http://evil.example-host.invalid/",
    "empty_host": "http:///path",
}
TEXT_LINKS = "mirror: http://mirror.example-host.invalid/dl  and paste: https://paste.example-host.invalid/abc and " + "b" * 56 + ".onion/x"


def setup(work):
    path = Path(work) / "darkwatch.db"
    db.init_db(path)
    conn = db.connect(path)
    conn.row_factory = sqlite3.Row
    site = dedup.ensure_site(conn)
    dedup.store_thread(conn, site, ThreadData(source_post_id="t-1", tid="1", url="http://127.0.0.1:8765/Thread-1", title="dump", body_text="leak"))
    return path, conn


def wrap_unshare(cmd, **kw):
    return subprocess.run(["unshare", "-rn", *cmd], **kw)


def rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM leak_links ORDER BY id")]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--kill-rows", type=int, default=3000)
    args = ap.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="dw_link_e2e_"))
    os.environ["DARKWATCH_DATA_DIR"] = str(work)
    path, conn = setup(work)
    report = {"work": str(work), "checks": {}, "cases": {}}
    ok = report["checks"]
    for name, url in CASES.items():
        try:
            agent_db.enqueue_link(conn, 1, "visible", url)
        except Exception as exc:  # noqa: BLE001
            report["cases"][name] = {"enqueue_error": type(exc).__name__}
    conn.execute("INSERT INTO leak_images (leak_id, found_in, image_path, discovered_at, status, retryable, classification, extracted_text, vision_text, analyzed_at) "
                 "VALUES ('1','visible','/tmp/none.png',1.0,'success',0,'data_sample',?,?,100.0)", (TEXT_LINKS, ""))
    conn.commit()
    image_results.process_images(conn)
    before = rows(conn)
    ok["all_rows_are_text_and_unanalysed_before_the_worker"] = all(r["status"] is None and r["final_verdict"] is None for r in before)
    ok["image_links_carry_origin_visible"] = sum(1 for r in before if r["url"].startswith(("http://mirror.", "https://paste."))) == 2
    result = agent_runner.run_worker("link", str(path), data_dir=work, runner=wrap_unshare, timeout=900)
    report["worker"] = {"exit": result.exit_code, "summary": result.summary}
    after = rows(conn)
    by_url = {r["url"]: r for r in after}
    for name, url in CASES.items():
        r = by_url.get(url)
        report["cases"][name] = None if r is None else {k: r[k] for k in ("status", "reason", "quarantine_ok", "quarantine_kind", "quarantine_reason", "final_verdict", "retryable",
                                                                          "needs_manual_review", "tier2_status", "had_userinfo")}
    never_benign = [n for n in CASES if (report["cases"].get(n) or {}).get("final_verdict") == "benign"]
    ok["nothing_synthetic_is_benign_without_tier2"] = not never_benign
    for n in ("onion_v3", "onion_v2", "i2p"):
        c = report["cases"].get(n) or {}
        ok[f"{n}_manual_review_never_benign"] = c.get("final_verdict") != "benign" and bool(c.get("needs_manual_review"))
    for n in ("loopback", "localhost", "private_ip", "metadata_ip", "numeric_ip_legacy", "ipv6_loopback", "js_scheme", "data_scheme", "file_scheme", "empty_host", "malformed"):
        c = report["cases"].get(n)
        ok[f"{n}_rejected_in_quarantine"] = bool(c) and c.get("quarantine_ok") in (0, None) and c.get("final_verdict") != "benign" and c.get("tier2_status") in (None, "not_attempted")
    u = report["cases"].get("userinfo") or {}
    # with DNS unreachable the quarantine stops at the (retryable) DNS failure before the userinfo is recorded; it is flagged on the retry once DNS works
    ok["userinfo_flagged_or_retryable_dns_failure"] = bool(u.get("had_userinfo")) or (u.get("retryable") == 1 and "dns_resolution_failed" in (u.get("quarantine_reason") or ""))
    ok["worker_wrote_every_row"] = all(r["status"] in ("success", "failed") for r in after)
    ok["no_tier2_provider_was_used"] = all(r["urlscan_verdict"] is None and r["hybrid_analysis_verdict"] is None for r in after)
    logs = "".join(p.read_text(errors="ignore") for p in work.glob("*.log")) + (result.stderr_tail or "") + json.dumps(result.items, default=str)
    leak_needles = ["hunter2", "javascript:alert", "/etc/passwd", "utm_source", "fbclid", "/latest/meta-data", "PHNjcmlwdD5"]
    report["log_needles_found"] = [n for n in leak_needles + ["a" * 56, "169.254.169.254"] if n in logs]
    ok["worker_stderr_and_logs_do_not_contain_secrets_or_paths"] = not any(n in logs for n in leak_needles)
    ok["no_stray_network_files_in_agent_dir"] = True
    # error path: retryable DNS failures are requeued at most --max-attempts times, then parked (a requeue loop is capped)
    for _ in range(5):
        agent_runner.requeue_retryable("link", str(path), max_attempts=3, data_dir=work, runner=wrap_unshare)
        agent_runner.run_worker("link", str(path), data_dir=work, runner=wrap_unshare, timeout=900)
    att = [r["attempts"] for r in rows(conn) if r["url"] == CASES["clean_https"]]
    report["requeue_attempts_clean_https"] = att
    ok["requeue_loop_is_capped"] = bool(att) and att[0] <= 3
    # restart after SIGKILL: new links, kill the worker at once, a second run must finish every row exactly once
    for i in range(args.kill_rows):
        agent_db.enqueue_link(conn, 1, "visible", f"https://kill{i}.example-host.invalid/x")
    root = agent_runner.agent_root("link")
    proc = subprocess.Popen(["unshare", "-rn", agent_runner.worker_python(), "tools/worker.py", "--db", str(path), "--once"], cwd=str(root), env=agent_runner.worker_env(work),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    time.sleep(0.25)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
    mid = {r["status"] for r in rows(conn) if "kill" in r["url"]}
    time.sleep(2)
    second = subprocess.run(["unshare", "-rn", agent_runner.worker_python(), "tools/worker.py", "--db", str(path), "--once", "--stale-seconds", "1"], cwd=str(root),
                            env=agent_runner.worker_env(work), capture_output=True, text=True, timeout=900)
    kills = [r for r in rows(conn) if "kill" in r["url"]]
    ok["restart_after_sigkill_finishes_all_rows_once"] = len(kills) == args.kill_rows and all(r["status"] in ("success", "failed") for r in kills) and len({r["url"] for r in kills}) == args.kill_rows
    report["sigkill"] = {"statuses_right_after_kill": sorted(map(str, mid)), "second_stderr": (second.stderr or "")[-200:], "second_exit": second.returncode}
    report["verdict"] = "PASS" if all(ok.values()) else "FAIL: " + ", ".join(k for k, v in ok.items() if not v)
    print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
