import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

# ---- safety nets that must be in place BEFORE anything of the project is imported --------------------------------------
# 1. every test uses a temp data directory: the real data/ (database, budget, limiter, flags) is never touched
_TEST_DATA = tempfile.mkdtemp(prefix="dw_test_data_")
os.environ["DARKWATCH_DATA_DIR"] = _TEST_DATA
atexit.register(shutil.rmtree, _TEST_DATA, ignore_errors=True)
# 2. no test (and no child process of a test) may open a connection outside the machine: Discord, the real forum, ...
_GUARD_DIR = str(Path(__file__).parent / "_netguard")
os.environ["PYTHONPATH"] = os.pathsep.join(p for p in (_GUARD_DIR, os.environ.get("PYTHONPATH", "")) if p)
sys.path.insert(0, _GUARD_DIR)
import netguard  # noqa: E402

netguard.install()

import pytest

from core import block_detector, config, rate_limiter
from tests.mock_forum.server import MockServer

MOCK_USER = "mockuser"
MOCK_CRED = "mock-credential-1"


@pytest.fixture(scope="session")
def _mock_server():
    server = MockServer(MOCK_USER, MOCK_CRED, port=config.MOCK_PORT).start()
    yield server
    server.stop()


@pytest.fixture
def mock(_mock_server):
    _mock_server.reset()
    return _mock_server


@pytest.fixture
def site(tmp_path, monkeypatch, mock):
    """Isolated data dir + instant limiter + mock credentials in the environment."""
    monkeypatch.setenv("SITE_USERNAME", MOCK_USER)
    monkeypatch.setenv("SITE_PASSWORD", MOCK_CRED)
    rate_limiter.configure(tmp_path, scale=0.0)
    yield tmp_path
    rate_limiter.configure(None)


@pytest.fixture(autouse=True)
def _no_external_network():
    """Fails any test that tried to reach a non-loopback address - even if the code swallowed the error."""
    before = len(netguard.VIOLATIONS)
    yield
    attempts = netguard.VIOLATIONS[before:]
    assert not attempts, f"test tried to use the external network: {attempts}"


@pytest.fixture(autouse=True)
def _clear_llm_mismatch_flag():
    """A wrong-model answer writes KILL_LLM_MISMATCH.flag into the (session-wide temp) data dir: never let it leak into other tests."""
    from core import config as _config
    flag = _config.DATA_DIR / "KILL_LLM_MISMATCH.flag"
    flag.unlink(missing_ok=True)
    yield
    flag.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _no_discord_from_the_pipeline(monkeypatch):
    """The Palestine pipeline's Discord policy (P12-E) must never reach the network in a test: the default notifier is replaced."""
    from core import palestine_notify
    monkeypatch.setattr(palestine_notify, "NOTIFY", lambda message: True)
