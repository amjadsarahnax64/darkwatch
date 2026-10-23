"""Smoke runs of tools/pilot_workflow_e2e.py (production orchestrator, fakes only, no real proxy): image workflow, link workflow (DNS + Tier2 fakes in a namespace), pilot rehearsal on the mock."""
import json
import shutil
import subprocess
import sys

import pytest

from core import agent_runner

pytestmark = pytest.mark.skipif(shutil.which("unshare") is None or subprocess.run(["unshare", "-rn", "true"]).returncode != 0 or not agent_runner.local_only_installed(),
                                reason="needs unshare and agent patch 3")


@pytest.mark.parametrize("part,extra", [("image", []), ("link", ["--skip-slow"]), ("rehearsal", [])])
def test_workflow_part_passes_every_check(tmp_path, part, extra):
    out = tmp_path / "r.json"
    proc = subprocess.run([sys.executable, "tools/pilot_workflow_e2e.py", "--part", part, "--no-real", "--out", str(out), *extra], capture_output=True, text=True, timeout=1500)
    rep = json.loads(out.read_text())
    failed = [c for c in rep["checks"] if not c["ok"]]
    assert not failed, failed
    assert proc.returncode == 0
