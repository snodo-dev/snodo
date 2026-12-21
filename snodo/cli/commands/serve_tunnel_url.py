"""Resolve the configured cloud tunnel endpoint for serve operations."""

from snodo.cloud_urls import resolve_cloud_urls


def get_cloud_tunnel_api_url() -> str:
    """Return the tunnel API URL or explain the missing custom deployment setting."""
    from snodo.config import ConfigManager

    url = resolve_cloud_urls(ConfigManager().load())["tunnel"]["url"]
    if url is None:
        raise ValueError(
            "This cloud deployment has no tunnel service configured (cloud.tunnel_api_url), "
            "so `snodo serve --tunnel` is not available. If the deployment offers one, "
            "run `snodo cloud discover <url>` or set it with "
            "`snodo cloud set-base-url --tunnel-api-url <url>`."
        )
    return url
