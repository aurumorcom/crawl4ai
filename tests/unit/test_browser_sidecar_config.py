import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "deploy" / "docker"))

from crawl4ai import BrowserConfig


@pytest.fixture
def config():
    return {
        "crawler": {
            "browser": {
                "backend": "chromium",
                "cdp_url": "ws://127.0.0.1:9222",
                "connect_timeout": 30,
                "reconnect": True,
                "kwargs": {"headless": True, "text_mode": False},
            }
        }
    }


def test_resolve_browser_settings_defaults(config, monkeypatch):
    from deploy.docker.utils import resolve_browser_settings

    monkeypatch.delenv("CRAWL4AI_BROWSER", raising=False)
    monkeypatch.delenv("CRAWL4AI_BROWSER_BACKEND", raising=False)
    monkeypatch.delenv("CRAWL4AI_BROWSER_CDP_URL", raising=False)

    assert resolve_browser_settings(config) == {
        "backend": "chromium",
        "cdp_url": "ws://127.0.0.1:9222",
        "connect_timeout": 30.0,
        "reconnect": True,
    }


def test_resolve_browser_settings_lightpanda(config, monkeypatch):
    from deploy.docker.utils import resolve_browser_settings

    monkeypatch.setenv("CRAWL4AI_BROWSER", "lightpanda")
    monkeypatch.setenv("CRAWL4AI_BROWSER_CDP_URL", "ws://127.0.0.1:9223")

    settings = resolve_browser_settings(config)
    assert settings["backend"] == "lightpanda"
    assert settings["cdp_url"] == "ws://127.0.0.1:9223"


def test_resolve_browser_settings_rejects_unknown_backend(config, monkeypatch):
    from deploy.docker.utils import resolve_browser_settings

    monkeypatch.setenv("CRAWL4AI_BROWSER", "firefox")
    with pytest.raises(ValueError, match="expected 'chromium' or 'lightpanda'"):
        resolve_browser_settings(config)


def test_build_sidecar_browser_config_ignores_routing_overrides(config, monkeypatch):
    from deploy.docker.utils import build_sidecar_browser_config

    monkeypatch.setenv("CRAWL4AI_BROWSER", "lightpanda")
    requested = BrowserConfig(
        browser_mode="dedicated",
        browser_backend="chromium",
        cdp_url="ws://attacker.invalid:9222",
        viewport_width=1440,
    )

    result = build_sidecar_browser_config(config, requested)
    assert result.browser_backend == "lightpanda"
    assert result.browser_mode == "custom"
    assert result.use_managed_browser is True
    assert result.cdp_url == "ws://127.0.0.1:9222"
    assert result.viewport_width == 1440


def test_untrusted_browser_backend_is_rejected():
    from crawl4ai.async_configs import (
        BrowserConfig,
        Provenance,
        UntrustedConfigError,
    )

    with pytest.raises(UntrustedConfigError):
        BrowserConfig.load(
            {
                "type": "BrowserConfig",
                "params": {"browser_backend": "lightpanda"},
            },
            provenance=Provenance.UNTRUSTED,
        )


def test_resolve_egress_proxy_hosts_loopback_default(monkeypatch):
    from deploy.docker.egress_proxy import resolve_egress_proxy_hosts

    monkeypatch.delenv("CRAWL4AI_EGRESS_PROXY_BIND_HOST", raising=False)
    monkeypatch.delenv("CRAWL4AI_EGRESS_PROXY_ADVERTISE_HOST", raising=False)

    assert resolve_egress_proxy_hosts("ws://127.0.0.1:9222") == ("127.0.0.1", None)
    assert resolve_egress_proxy_hosts("http://localhost:9222") == ("127.0.0.1", None)


def test_resolve_egress_proxy_hosts_remote_sidecar(monkeypatch):
    import socket
    from deploy.docker.egress_proxy import resolve_egress_proxy_hosts

    monkeypatch.delenv("CRAWL4AI_EGRESS_PROXY_BIND_HOST", raising=False)
    monkeypatch.delenv("CRAWL4AI_EGRESS_PROXY_ADVERTISE_HOST", raising=False)

    bind, adv = resolve_egress_proxy_hosts("http://crawl4ai-cloak-sidecar:9222")
    assert bind == "0.0.0.0"
    assert adv == socket.gethostname()

    monkeypatch.setenv("CRAWL4AI_EGRESS_PROXY_ADVERTISE_HOST", "crawl4ai")
    assert resolve_egress_proxy_hosts("http://cloakbrowser:9222") == ("0.0.0.0", "crawl4ai")
