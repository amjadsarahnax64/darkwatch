"""Hardening L3 (mutation testing): pins for site_guard decisions that no earlier test checked individually."""
import pytest

from core import config, site_guard

LOOP = f"127.0.0.1:{config.MOCK_PORT}"


@pytest.mark.parametrize("url", [f"http://{LOOP}/a\\b", f"http://{LOOP}/a b", f"http://{LOOP}/a\tb", f"http://{LOOP}/a\x00b",
                                 f"http://{LOOP}/a\x7fb", f"http://{LOOP}/a\nb"])
def test_each_of_backslash_whitespace_and_control_characters_is_refused_on_its_own(url, tmp_path):
    # SG01-SG03: the three character classes of the parser-differential rule must each be enforced separately
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(url, "GET", data_dir=tmp_path)


@pytest.mark.parametrize("url", ["about://evil.example/x", "data://evil.example/x", "blob://evil.example/x"])
def test_inert_schemes_with_an_authority_are_refused(url, tmp_path):
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(url, "GET", data_dir=tmp_path)
    for ok in ("about:blank", "data:text/html,hi"):
        site_guard.check_url_allowed(ok, "GET", data_dir=tmp_path)  # control: inert, no network


@pytest.mark.parametrize("host", ["localhost.evil.example", "notlocalhost", "evil-localhost.example", "localhostx", "xlocalhost"])
def test_only_the_exact_name_localhost_is_loopback(host, tmp_path):
    assert site_guard.is_loopback_host(host) is False
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(f"http://{host}/x", "GET", data_dir=tmp_path)
    assert site_guard.is_loopback_host("LocalHost") is True


@pytest.mark.parametrize("url", ["http:///x", "http://:80/x", "https:///"])
def test_a_url_without_a_host_is_never_loopback(url, tmp_path):
    assert site_guard.is_loopback_host(None) is False and site_guard.is_loopback_host("") is False
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed(url, "GET", data_dir=tmp_path)
