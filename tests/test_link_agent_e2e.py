"""Phase II: LinkAgent end to end on SYNTHETIC links inside an empty network namespace (nothing can leave the machine)."""
import json
import shutil
import subprocess
import sys

import pytest

from core import agent_runner

pytestmark = pytest.mark.skipif(shutil.which("unshare") is None or subprocess.run(["unshare", "-rn", "true"]).returncode != 0, reason="needs unshare -rn")


def test_link_agent_e2e_passes_offline(tmp_path):
    out = tmp_path / "r.json"
    proc = subprocess.run([sys.executable, "tools/link_agent_e2e.py", "--kill-rows", "400", "--out", str(out)], capture_output=True, text=True, timeout=600)
    report = json.loads(out.read_text())
    assert report["verdict"] == "PASS", (report["verdict"], proc.stderr[-300:])
    assert report["worker"]["exit"] == 0


def test_the_worker_runs_without_tier2_keys():
    env = agent_runner.worker_env()
    assert not any("API_KEY" in k for k in env)
