"""Set and report cloud service URLs for a deployment."""

from urllib.parse import urlsplit, urlunsplit


_URL_OPTIONS = {
    "lease_url": "--lease-url",
    "liveness_url": "--liveness-url",
    "models_url": "--models-url",
    "tunnel_api_url": "--tunnel-api-url",
    "oauth_metadata_url": "--oauth-metadata-url",
}
_SERVICES = (
    ("ingest", "API", "--url"),
    ("lease", "lease", "--lease-url"),
    ("liveness", "liveness", "--liveness-url"),
    ("models", "models", "--models-url"),
    ("tunnel", "tunnel", "--tunnel-api-url"),
    ("oauth_metadata", "OAuth metadata", "--oauth-metadata-url"),
)


def _validate_url(value: str, option: str) -> tuple[str | None, str | None]:
    """Return normalized URL or a safe, option-specific validation error."""
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        parsed.port
    except ValueError:
        return None, f"{option} must be an absolute URL without credentials, query, or fragment."
    loopback = host in {"localhost", "127.0.0.1", "::1"}
    if (
        not parsed.scheme or not parsed.netloc or not host
        or parsed.scheme.lower() not in ({"https", "http"} if loopback else {"https"})
        or parsed.username is not None or parsed.password is not None
        or parsed.query or parsed.fragment
    ):
        return None, f"{option} must be an absolute HTTPS URL (HTTP is allowed only for loopback), without credentials, query, or fragment."
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "")), None


def cloud_set_base_url_command(
    url: str,
    *,
    lease_url: str | None = None,
    liveness_url: str | None = None,
    models_url: str | None = None,
    tunnel_api_url: str | None = None,
    oauth_metadata_url: str | None = None,
    dry_run: bool = False,
) -> int:
    """Validate, atomically store, and report cloud service URLs."""
    values = {"base_url": ("--url", url)}
    values.update({key: (_URL_OPTIONS[key], value) for key, value in {
        "lease_url": lease_url, "liveness_url": liveness_url, "models_url": models_url,
        "tunnel_api_url": tunnel_api_url, "oauth_metadata_url": oauth_metadata_url,
    }.items() if value is not None})
    normalized = {}
    for key, (option, value) in values.items():
        valid, error = _validate_url(value, option)
        if error:
            import sys
            print(f"Error: {error}", file=sys.stderr)
            return 1
        normalized[key] = valid

    from snodo.config import ConfigManager
    from snodo.cloud_urls import resolve_cloud_urls

    manager = ConfigManager()
    config = manager.load()
    if not manager.config_path.exists():
        config.get("cloud", {}).pop("api_url", None)
        config.get("cloud", {}).pop("tunnel_api_url", None)
    cloud = config.setdefault("cloud", {})
    if not isinstance(cloud, dict):
        cloud = config["cloud"] = {}
    cloud.update(normalized)
    if not dry_run:
        manager.save(config)

    resolved = resolve_cloud_urls(config)
    for service, label, option in _SERVICES:
        item = resolved[service]
        if item["url"]:
            print(f"{label}: {item['url']} (source: {item['source']})")
        else:
            print(f"{label}: not configured; this feature will not run until {option} is set (source: unset).")
    if cloud.get("api_url"):
        print(f"cloud.api_url overrides the base URL: {cloud['api_url']}")
    return 0
