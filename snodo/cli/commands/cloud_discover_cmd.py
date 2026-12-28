"""Discover and confirm a cloud deployment's public service settings."""

import sys
from typing import Optional

import typer

from snodo.cli.commands.cloud_base_url_cmd import store_cloud_service_urls, validate_url
from snodo.cloud_discovery import DiscoveryError, parse_cloud_discovery
from snodo.cloud_urls import resolve_cloud_urls
from snodo.config import ConfigManager
from snodo.infrastructure.cloud_discovery_client import CloudDiscoveryError, fetch_cloud_discovery
from snodo.version import __version__

_DEFAULT_CLOUD = "https://app.snodo.dev/"
_SERVICES = (
    ("API", "base_url"), ("lease", "lease_url"),
    ("liveness", "liveness_url"), ("models", "models_url"),
    ("tunnel", "tunnel_api_url"), ("OAuth metadata", "oauth_metadata_url"),
    ("config", "config_api_url"),
)


def cloud_discover_command(
    url: Optional[str] = None, *, yes: bool = False, dry_run: bool = False, no_browser: bool = False,
) -> int:
    """Preview discovery settings and apply them only with confirmation."""
    if url is None:
        if not (yes or dry_run):
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                print(f"Error: give an address or use --yes for {_DEFAULT_CLOUD}", file=sys.stderr)
                return 1
            try:
                answer = input(f"Do you want to use {_DEFAULT_CLOUD} for discovery? [Y/n] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = None
            if answer not in {"", "y", "yes"}:
                print("Cancelled; nothing was written. `snodo cloud discover <url>` discovers another deployment.", file=sys.stderr)
                return 1
        url = _DEFAULT_CLOUD
    address, error = validate_url(url, "<url>")
    if error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    try:
        document = parse_cloud_discovery(fetch_cloud_discovery(address), running_version=__version__)
    except (CloudDiscoveryError, DiscoveryError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if document.client_is_older:
        print(f"Error: this cloud requires snodo {document.min_client_version} or newer; update snodo.", file=sys.stderr)
        return 1

    settings = document.cloud_config()
    settings.setdefault("base_url", address)
    # Check before displaying any document URL, and again in the settings writer.
    for key, value in settings.items():
        normalized, error = validate_url(value, key)
        if error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
        settings[key] = normalized

    manager = ConfigManager()
    config = manager.load()
    cloud = config.get("cloud", {})
    cloud = cloud if isinstance(cloud, dict) else {}
    previous = dict(cloud)
    if not manager.config_path.exists():
        previous.pop("api_url", None)
        previous.pop("tunnel_api_url", None)
        previous.pop("config_api_url", None)
    updated = dict(previous)
    for _, key in _SERVICES:
        updated.pop(key, None)
    updated.pop("api_url", None)
    updated.update(settings)
    old_api = resolve_cloud_urls({"cloud": previous})["ingest"]["url"]
    new_api = resolve_cloud_urls({"cloud": updated})["ingest"]["url"]

    if document.edition:
        print(f"Edition: {document.edition}")
    if document.version:
        print(f"Version: {document.version}")
    for label, key in _SERVICES:
        print(f"{label}: {settings.get(key) or 'not offered by this cloud'}")
    changes = [key for key in (*[key for _, key in _SERVICES], "api_url")
               if previous.get(key) != updated.get(key) or (key in previous) != (key in updated)]
    if changes:
        print("Configuration changes: " + ", ".join(f"cloud.{key}" for key in changes))
    else:
        print("Configuration is unchanged.")
    if old_api != new_api:
        print("The stored cloud sign-in and recorded sync refusals will be cleared; sync cursors will be kept.")
    if dry_run:
        return 0
    if not yes:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print("Error: confirmation is needed at a terminal; use --yes to apply.", file=sys.stderr)
            return 1
        try:
            answer = input("Apply these settings? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer not in {"y", "yes"}:
            print("Cancelled; nothing was written.", file=sys.stderr)
            return 1
    result = store_cloud_service_urls(
        settings.pop("base_url"), **settings, replace=True,
        next_step_hint="cloud settings were stored.",
    )
    if result:
        return result
    if not settings.get("oauth_metadata_url"):
        print("Sign-in is not available from this cloud. An API key works with `snodo cloud connect <key>`.")
        return 0
    if not changes:
        from snodo.infrastructure.cloud_oauth_store import load_oauth_state

        state = load_oauth_state()
        if state.access_token and not state.is_expired():
            print("Already signed in; skipping sign-in.")
            return 0
    # cloud_cmd registers this module, so importing its command must be deferred.
    from snodo.cli.commands.cloud_cmd import cloud_login_command

    result = cloud_login_command(no_browser=no_browser)
    if result:
        print("Cloud settings were stored. Run `snodo cloud login` to try signing in again.", file=sys.stderr)
    return result


def cloud_discover(
    url: Optional[str] = typer.Argument(None, help="Cloud deployment address; defaults to the snodo cloud"),
    yes: bool = typer.Option(False, "--yes", help="Apply without asking for confirmation"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without writing"),
    no_browser: bool = typer.Option(False, "--no-browser", help="Sign in without opening a browser"),
):
    """Discover and apply cloud service URLs."""
    code = cloud_discover_command(url, yes=yes, dry_run=dry_run, no_browser=no_browser)
    if code:
        raise typer.Exit(code=code)
