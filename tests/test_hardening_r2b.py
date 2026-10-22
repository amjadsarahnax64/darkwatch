"""Hardening round 2 (b): the owner's proxies and the dashboard are never a request target, not even on loopback."""
import pytest

from core import config, site_guard


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080/v1/models", "http://localhost:8081/", "http://[::1]:8080/", "http://127.0.0.1:8081/x",
                                 "http://127.0.0.1:8082/v1/models", "http://localhost:8082/", "http://[::1]:8082/x",
                                 f"http://127.0.0.1:{config.DASHBOARD_PORT}/"])
def test_L6_03_protected_local_ports_are_refused_for_every_method(url):
    for method in ("GET", "POST"):
        with pytest.raises(site_guard.RealSiteRefused):
            site_guard.check_url_allowed(url, method)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/Forum", "http://localhost:9/", "http://127.0.0.1/"])
def test_L6_03_other_loopback_targets_still_work(url):
    site_guard.check_url_allowed(url)


def test_L6_03_a_redirect_or_scraped_link_to_a_proxy_port_is_refused_with_the_gate_open(tmp_path, monkeypatch):
    monkeypatch.setattr(site_guard, "real_host", lambda: "forum.example")
    site_guard.write_signed_flag(tmp_path, "PILOT_GATE_OPEN.flag")
    with pytest.raises(site_guard.RealSiteRefused):
        site_guard.check_url_allowed("http://127.0.0.1:8080/v1", "GET", data_dir=tmp_path)
