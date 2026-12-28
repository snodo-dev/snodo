"""Tests for unified cloud service URL resolution."""

from snodo.cloud_urls import resolve_cloud_urls
from snodo.config import (
    DEFAULT_CLOUD_API_URL,
    DEFAULT_CLOUD_MODELS_URL,
    DEFAULT_CONFIG_API_URL,
    DEFAULT_CLOUD_OAUTH_METADATA_URL,
    DEFAULT_TUNNEL_API_URL,
    derive_liveness_url,
    get_cloud_ingest_url,
    get_cloud_lease_url,
    get_cloud_liveness_url,
)


def test_base_url_moves_ingest_lease_and_liveness():
    config = {"cloud": {"base_url": "https://api.example.test"}}
    assert get_cloud_ingest_url(config) == "https://api.example.test"
    assert get_cloud_lease_url(config) == "https://app.example.test"
    assert get_cloud_liveness_url(config) == "https://app.example.test"
    urls = resolve_cloud_urls(config)
    assert urls["ingest"] == {"url": "https://api.example.test", "source": "base"}


def test_api_url_wins_over_base_url():
    config = {"cloud": {"api_url": "https://api.explicit.test", "base_url": "https://api.base.test"}}
    assert get_cloud_ingest_url(config) == "https://api.explicit.test"
    assert resolve_cloud_urls(config)["ingest"]["source"] == "own key"


def test_default_and_custom_deployments_resolve_optional_services():
    defaults = resolve_cloud_urls({})
    assert defaults["ingest"] == {"url": DEFAULT_CLOUD_API_URL, "source": "default"}
    assert defaults["models"]["url"] == DEFAULT_CLOUD_MODELS_URL
    assert defaults["tunnel"]["url"] == DEFAULT_TUNNEL_API_URL
    assert defaults["config"] == {"url": DEFAULT_CONFIG_API_URL, "source": "default"}
    assert DEFAULT_CONFIG_API_URL == "https://app.snodo.dev/v1/config"
    assert defaults["oauth_metadata"]["url"] == DEFAULT_CLOUD_OAUTH_METADATA_URL

    custom = resolve_cloud_urls({"cloud": {"base_url": "https://api.custom.test/"}})
    for service in ("models", "tunnel", "oauth_metadata", "config"):
        assert custom[service] == {"url": None, "source": "unset"}


def test_own_optional_urls_win_for_default_and_custom_deployments():
    configured = {
        "models_url": "https://models.custom.test",
        "tunnel_api_url": "https://tunnel.custom.test",
        "config_api_url": "https://config.custom.test/v1/config",
        "oauth_metadata_url": "https://auth.custom.test",
    }
    for config in ({"cloud": configured}, {"cloud": {**configured, "base_url": "https://custom.test"}}):
        resolved = resolve_cloud_urls(config)
        assert resolved["models"] == {"url": configured["models_url"], "source": "own key"}
        assert resolved["tunnel"] == {"url": configured["tunnel_api_url"], "source": "own key"}
        assert resolved["config"] == {"url": configured["config_api_url"], "source": "own key"}
        assert resolved["oauth_metadata"] == {"url": configured["oauth_metadata_url"], "source": "own key"}


def test_blank_base_url_is_ignored():
    config = {"cloud": {"base_url": " \t "}}
    assert get_cloud_ingest_url(config) == DEFAULT_CLOUD_API_URL
    assert resolve_cloud_urls(config)["ingest"] == {"url": DEFAULT_CLOUD_API_URL, "source": "default"}


def test_lease_and_liveness_derivation_matches_existing_rule():
    config = {"cloud": {"base_url": "https://edge.example.test/path"}}
    derived = derive_liveness_url("https://edge.example.test/path")
    urls = resolve_cloud_urls(config)
    assert urls["lease"] == {"url": derived, "source": "derived"}
    assert urls["liveness"] == {"url": derived, "source": "derived"}
