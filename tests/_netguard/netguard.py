"""Test-only network tripwire: in a test run NO socket may leave the machine. Only loopback (127.0.0.0/8, ::1, localhost) and
unix sockets are allowed; anything else (discord.com, the real forum, a proxy on another host, DNS for a real name) raises
NetworkGuardError AND is recorded, so even a caller that swallows the exception makes the test fail (autouse fixture).
Installed in the pytest process by tests/conftest.py and in every child python process through sitecustomize.py."""
import contextlib
import ipaddress
import socket

VIOLATIONS = []
_installed = False
_ALLOWED_NAMES = {"", "localhost", "ip6-localhost"}


class NetworkGuardError(AssertionError):
    pass


def _is_loopback(host):
    if host is None or isinstance(host, (bytes, bytearray)) and not host:
        return True
    if isinstance(host, (bytes, bytearray)):
        host = host.decode("ascii", "replace")
    host = str(host).strip("[]")
    if host.lower() in _ALLOWED_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _check(host, what):
    if not _is_loopback(host):
        VIOLATIONS.append(f"{what} {host!r}")
        raise NetworkGuardError(f"external network access in a test: {what} {host!r}")


def install():
    global _installed
    if _installed:
        return
    _installed = True
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_getaddrinfo, real_gethostbyname = socket.getaddrinfo, socket.gethostbyname

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            _check(address[0], "connect to")
        return real_connect(self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            _check(address[0], "connect to")
        return real_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        _check(host, "DNS lookup of")
        return real_getaddrinfo(host, *args, **kwargs)

    def gethostbyname(host):
        _check(host, "DNS lookup of")
        return real_gethostbyname(host)
    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.getaddrinfo, socket.gethostbyname = getaddrinfo, gethostbyname


@contextlib.contextmanager
def expect_violation():
    """For the tripwire's own tests: the violation is expected, so it is removed from the record afterwards."""
    before = len(VIOLATIONS)
    yield VIOLATIONS
    del VIOLATIONS[before:]
