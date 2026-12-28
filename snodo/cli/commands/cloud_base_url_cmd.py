"""Set and report cloud service URLs for a deployment."""

from urllib.parse import urlsplit, urlunsplit


_URL_OPTIONS = {
    "lease_url": "--lease-url",
    "liveness_url": "--liveness-url",
    "models_url": "--models-url",
    "tunnel_api_url": "--tunnel-api-url",
    "oauth_metadata_url": "--oauth-metadata-url",
    "config_api_url": "--config-api-url",
}
_SERVICES = (
    ("ingest", "API", "--url"),
    ("lease", "lease", "--lease-url"),
    ("liveness", "liveness", "--liveness-url"),
    ("models", "models", "--models-url"),
    ("tunnel", "tunnel", "--tunnel-api-url"),
    ("oauth_metadata", "OAuth metadata", "--oauth-metadata-url"),
    ("config", "config", "--config-api-url"),
)


def validate_url(value: str, option: str) -> tuple[str | None, str | None]:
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


def store_cloud_service_urls(
    url: str,
    *,
    lease_url: str | None = None,
    liveness_url: str | None = None,
    models_url: str | None = None,
    tunnel_api_url: str | None = None,
    oauth_metadata_url: str | None = None,
    config_api_url: str | None = None,
    dry_run: bool = False,
    keep_oauth: bool = False,
    resend_history: bool = False,
    replace: bool = False,
    next_step_hint: str = "run `snodo cloud connect <key>` with a key for the new deployment.",
) -> int:
    """Validate, atomically store, and report URLs; optionally replace all service URLs.

    The next-step hint is a sentence starting with a lowercase verb.
    """
    values = {"base_url": ("--url", url)}
    values.update({key: (_URL_OPTIONS[key], value) for key, value in {
        "lease_url": lease_url, "liveness_url": liveness_url, "models_url": models_url,
        "tunnel_api_url": tunnel_api_url, "oauth_metadata_url": oauth_metadata_url,
        "config_api_url": config_api_url,
    }.items() if value is not None})
    normalized = {}
    for key, (option, value) in values.items():
        valid, error = validate_url(value, option)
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
        config.get("cloud", {}).pop("config_api_url", None)
    previous_resolved = resolve_cloud_urls(config)
    previous_ingest_url = previous_resolved["ingest"]["url"]
    cloud = config.setdefault("cloud", {})
    if not isinstance(cloud, dict):
        cloud = config["cloud"] = {}
    if replace:
        for key in (*_URL_OPTIONS, "api_url"):
            cloud.pop(key, None)
    cloud.update(normalized)
    if not dry_run:
        manager.save(config)

    resolved = resolve_cloud_urls(config)
    changed_server = previous_ingest_url != resolved["ingest"]["url"]
    if changed_server:
        from snodo.infrastructure.serve_registry import list_serve_processes

        serve_processes = list_serve_processes()
        if serve_processes:
            prefix = "Would show" if dry_run else "Running"
            print(f"{prefix} snodo serve processes (pid):")
            for process in serve_processes:
                print(f"  pid {process['pid']}")
            print("They keep serving links for the old URLs until restarted.")
        else:
            print("No running snodo serve process was found.")
        if dry_run:
            print("Would clear stored cloud sign-in, including the registered client id (tokens will not be revoked at the old server)." if not keep_oauth else "Would keep the stored cloud sign-in.")
            print("Would clear all recorded cloud sync refusals.")
            print("Would reset cloud sync cursors for history resend." if resend_history else "Would keep cloud sync cursors.")
            print(f"Afterward, {next_step_hint}")
        else:
            if keep_oauth:
                print("Kept stored cloud sign-in.")
            else:
                from snodo.infrastructure.cloud_oauth_store import clear_oauth_state

                clear_oauth_state(keep_client_id=False)
                print("Cleared stored cloud sign-in, including the registered client id; tokens were not revoked at the old server.")
            from snodo.infrastructure.cloud_sync_reset import clear_all_refusals, reset_all_cursors

            clear_all_refusals()
            print("Cleared all recorded cloud sync refusals.")
            if resend_history:
                reset_all_cursors()
                print("Reset cloud sync cursors; history will be resent on the next sync.")
            else:
                print("Kept cloud sync cursors.")
            print(next_step_hint[:1].upper() + next_step_hint[1:])
    else:
        print("Resolved ingest URL is unchanged; left stored cloud state alone.")
    for service, label, option in _SERVICES:
        item = resolved[service]
        if item["url"]:
            print(f"{label}: {item['url']} (source: {item['source']})")
        else:
            print(f"{label}: not configured; this feature will not run until {option} is set (source: unset).")
    if cloud.get("api_url"):
        print(f"cloud.api_url overrides the base URL: {cloud['api_url']}")
    return 0


def cloud_set_base_url_command(
    url: str,
    *,
    lease_url: str | None = None,
    liveness_url: str | None = None,
    models_url: str | None = None,
    tunnel_api_url: str | None = None,
    oauth_metadata_url: str | None = None,
    config_api_url: str | None = None,
    dry_run: bool = False,
    keep_oauth: bool = False,
    resend_history: bool = False,
) -> int:
    """Implement the manual set-base-url command in merge mode."""
    return store_cloud_service_urls(
        url, lease_url=lease_url, liveness_url=liveness_url, models_url=models_url,
        tunnel_api_url=tunnel_api_url, oauth_metadata_url=oauth_metadata_url,
        config_api_url=config_api_url,
        dry_run=dry_run, keep_oauth=keep_oauth, resend_history=resend_history,
    )
