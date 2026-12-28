"""Resolve configured cloud service URLs and explain their source."""

from __future__ import annotations

from typing import Any


def resolve_cloud_urls(config: dict[str, Any]) -> dict[str, dict[str, str | None]]:
    """Return each cloud URL with its source (own key, base, derived, default, unset).

    Custom deployments deliberately do not inherit production-only model,
    tunnel, config, or OAuth endpoints unless those endpoints are explicitly configured.
    """
    from snodo.config import (
        DEFAULT_CLOUD_API_URL,
        DEFAULT_CLOUD_MODELS_URL,
        DEFAULT_CONFIG_API_URL,
        DEFAULT_CLOUD_OAUTH_METADATA_URL,
        DEFAULT_TUNNEL_API_URL,
        derive_liveness_url,
    )

    cloud = config.get("cloud") if isinstance(config, dict) else None
    cloud = cloud if isinstance(cloud, dict) else {}

    def configured(*keys: str) -> tuple[str | None, str | None]:
        for key in keys:
            value = cloud.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip(), "own key"
        return None, None

    ingest, source = configured("api_url")
    if ingest is None:
        ingest, source = configured("base_url")
        if ingest is not None:
            source = "base"
    if ingest is None:
        ingest, source = DEFAULT_CLOUD_API_URL, "default"
    assert source is not None
    custom = ingest.strip().rstrip("/") != DEFAULT_CLOUD_API_URL.rstrip("/")

    lease, lease_source = configured("lease_url", "lease_api_url")
    if lease is None:
        lease, lease_source = derive_liveness_url(ingest), "derived"

    liveness, liveness_source = configured("liveness_url", "liveness_api_url")
    if liveness is None:
        liveness, liveness_source = derive_liveness_url(ingest), "derived"

    def custom_sensitive(key: str, default: str) -> tuple[str | None, str]:
        value, own_source = configured(key)
        if value is not None:
            return value, own_source or "own key"
        return (None, "unset") if custom else (default, "default")

    models, models_source = custom_sensitive("models_url", DEFAULT_CLOUD_MODELS_URL)
    tunnel, tunnel_source = custom_sensitive("tunnel_api_url", DEFAULT_TUNNEL_API_URL)
    config_url, config_source = custom_sensitive("config_api_url", DEFAULT_CONFIG_API_URL)
    oauth, oauth_source = custom_sensitive("oauth_metadata_url", DEFAULT_CLOUD_OAUTH_METADATA_URL)

    return {
        "ingest": {"url": ingest, "source": source},
        "lease": {"url": lease, "source": lease_source},
        "liveness": {"url": liveness, "source": liveness_source},
        "models": {"url": models, "source": models_source},
        "tunnel": {"url": tunnel, "source": tunnel_source},
        "oauth_metadata": {"url": oauth, "source": oauth_source},
        "config": {"url": config_url, "source": config_source},
    }
