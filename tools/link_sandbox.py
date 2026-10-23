"""Sandbox launcher for the LinkAgent worker: runs INSIDE `unshare -rnm` (an empty network namespace + its own mount namespace), so nothing can leave the machine.
It brings loopback up, bind-mounts a private /etc/hosts (the names the test wants to RESOLVE -> a public-looking address, nothing is ever connected to it), starts local
FAKE Tier2 providers (urlscan-like and Hybrid-Analysis-like, behaviour chosen by the host name in the submitted URL) and then runs the worker command it was given.
The agent is configured ONLY through its own environment (DARKWATCH_URLSCAN_BASE_URL / DARKWATCH_HYBRID_ANALYSIS_BASE_URL / API keys): the agent code is unchanged.

  DARKWATCH_LINK_WRAPPER="unshare -rnm <python> tools/link_sandbox.py --hosts HOSTS_FILE --log LOG.jsonl --"   (the worker command follows the --)

Host-name behaviour (the part before the first '.' of the submitted URL's host):
  benign*   both providers: clean            mal*      both: malicious           sus*   urlscan suspicious, HA clean
  uafail*   urlscan HTTP 500, HA clean       hafail*   HA HTTP 500, urlscan clean   bothfail*  both HTTP 500
  empty*    both answer 200 with an EMPTY verdict object (unusable)               slow*  answers after the agent's poll window (never finishes)
  anything else: both clean (so 'benign needs two complete providers' is what the tests look at)."""
import argparse
import fcntl
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

LOG = {"path": None, "delay": 0.0}
JOBS = {}


def log(rec):
    if LOG["path"]:
        with open(LOG["path"], "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec) + "\n")


def behaviour(url):
    host = (urlparse(url).hostname or "").split(".")[0].lower()
    for key in ("bothfail", "uafail", "hafail", "empty", "slow", "benign", "mal", "sus"):
        if host.startswith(key):
            return key
    return "benign"


class Urlscan(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        time.sleep(LOG["delay"])
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        b = behaviour(body.get("url", ""))
        log({"provider": "urlscan", "op": "submit", "behaviour": b, "host": urlparse(body.get("url", "")).hostname, "path_len": len(urlparse(body.get("url", "")).path), "has_userinfo": "@" in (urlparse(body.get("url", "")).netloc)})
        if b in ("uafail", "bothfail"):
            return self._send(500, {"message": "boom"})
        jid = uuid.uuid4().hex
        JOBS[jid] = b
        base = f"http://127.0.0.1:{self.server.server_port}"
        self._send(200, {"uuid": jid, "api": f"{base}/api/v1/result/{jid}/", "result": f"{base}/result/{jid}/"})

    def do_GET(self):
        jid = self.path.strip("/").split("/")[-1]
        b = JOBS.get(jid, "benign")
        if b == "slow":
            return self._send(404, {})
        overall = {"malicious": True, "score": 90, "categories": ["phishing"]} if b == "mal" else {"malicious": False, "score": 10, "categories": []} if b == "sus" else {} if b == "empty" else {"malicious": False, "score": 0, "categories": []}
        self._send(200, {"verdicts": {"overall": overall}})

    log_message = lambda *a: None  # noqa: E731


class Hybrid(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        time.sleep(LOG["delay"])
        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
        url = (form.get("url") or [""])[0]
        b = behaviour(url)
        log({"provider": "hybrid", "op": "submit", "behaviour": b, "host": urlparse(url).hostname, "path_len": len(urlparse(url).path), "has_userinfo": "@" in urlparse(url).netloc})
        if b in ("hafail", "bothfail"):
            return self._send(500, {"message": "boom"})
        jid = uuid.uuid4().hex
        JOBS["h" + jid] = b
        self._send(200, {"id": jid})

    def do_GET(self):
        jid = self.path.strip("/").split("/")[-1]
        b = JOBS.get("h" + jid, "benign")
        if b == "slow":
            return self._send(200, {"finished": False})
        if b == "mal":
            return self._send(200, {"finished": True, "verdict": "malicious", "threat_score": 90, "scanners": [{"status": "malicious"}]})
        if b == "sus":
            return self._send(200, {"finished": True, "verdict": "no specific threat", "threat_score": 0, "scanners": [{"status": "no-result"}]})
        if b == "empty":
            return self._send(200, {"finished": True})
        self._send(200, {"finished": True, "verdict": "no specific threat", "threat_score": 0, "scanners": [{"status": "no-result"}]})

    log_message = lambda *a: None  # noqa: E731


def loopback_up():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ifr = struct.pack("16sH14s", b"lo", 0, b"")
    flags = struct.unpack("16sH14s", fcntl.ioctl(s, 0x8913, ifr))[1]            # SIOCGIFFLAGS
    fcntl.ioctl(s, 0x8914, struct.pack("16sH14s", b"lo", flags | 0x1, b""))     # SIOCSIFFLAGS: IFF_UP


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", required=True)
    ap.add_argument("--log")
    ap.add_argument("--delay", type=float, default=0.0, help="seconds each provider call takes (lets a test kill the worker mid-run)")
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    LOG["path"], LOG["delay"] = a.log, a.delay
    ifaces = [line.split(":")[0].strip() for line in open("/proc/net/dev").read().splitlines()[2:] if ":" in line]
    if ifaces != ["lo"]:                      # audit M5: refuse to run (and to bind-mount over /etc/hosts) outside an EMPTY network namespace
        print("link_sandbox: refused: not inside an empty network namespace (interfaces: %s); run it via `unshare -rnm`" % ",".join(ifaces), file=sys.stderr)
        return 2
    loopback_up()
    subprocess.run(["mount", "--bind", a.hosts, "/etc/hosts"], check=True)          # private mount namespace: the real /etc/hosts of the machine is untouched
    ua, ha = ThreadingHTTPServer(("127.0.0.1", 0), Urlscan), ThreadingHTTPServer(("127.0.0.1", 0), Hybrid)
    for s in (ua, ha):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    env = dict(os.environ)
    env.update({"DARKWATCH_URLSCAN_BASE_URL": f"http://127.0.0.1:{ua.server_port}", "DARKWATCH_HYBRID_ANALYSIS_BASE_URL": f"http://127.0.0.1:{ha.server_port}",
                "DARKWATCH_URLSCAN_API_KEY": "fake-local-key", "DARKWATCH_HYBRID_ANALYSIS_API_KEY": "fake-local-key"})
    try:
        return subprocess.run(cmd, env=env).returncode
    finally:
        for s in (ua, ha):
            s.shutdown()


if __name__ == "__main__":
    sys.exit(main())
