"""Smoke run of tools/agents_full_e2e.py (30 leaks, no real proxy): the whole production chain of BOTH agents against ground truth, in a subprocess so its temp env stays out of this process."""
import json
import shutil
import subprocess
import sys

import pytest

from core import agent_runner

pytestmark = pytest.mark.skipif(shutil.which("unshare") is None or subprocess.run(["unshare", "-rn", "true"]).returncode != 0 or not agent_runner.local_only_installed(),
                                reason="needs unshare -rn and agent patch 3")


def test_full_chain_smoke_passes_every_check(tmp_path):
    out = tmp_path / "r.json"
    proc = subprocess.run([sys.executable, "tools/agents_full_e2e.py", "--leaks", "30", "--no-real", "--out", str(out)], capture_output=True, text=True, timeout=900)
    rep = json.loads(out.read_text())
    failed = [c for c in rep["checks"] if not c["ok"]]
    assert not failed, failed
    assert rep["images"]["palestine_signal"]["fn"] == 0 and rep["links"]["benign"] == 0 and rep["kill"]["link_unfinished"] == 0, proc.stdout[-500:]
