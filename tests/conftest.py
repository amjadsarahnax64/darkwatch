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
