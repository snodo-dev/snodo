"""Cloud command — snodo cloud connect / disconnect / status / sync.

FILE: snodo/cli/commands/cloud_cmd.py
"""

import base64
import inspect
import json
import os
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import typer

from snodo.cli.commands.cloud_discover_cmd import cloud_discover

# ---------------------------------------------------------------------------
# Self-registering Typer app (discovered by snodo/cli/main.py discovery loop)
# ---------------------------------------------------------------------------

COMMAND_NAME = "cloud"

app = typer.Typer(invoke_without_command=True, help="Manage snodo cloud connection and audit sync")


@app.callback()
def _cloud_callback(ctx: typer.Context):
    """Manage snodo cloud connection and audit sync."""
    if ctx.invoked_subcommand is None:
        print(ctx.get_help())


app.command(name="discover")(cloud_discover)


@app.command(name="set-base-url")
def cloud_set_base_url(
    url: str = typer.Argument(..., help="Base URL for this cloud deployment"),
    lease_url: str | None = typer.Option(None, "--lease-url", help="Lease service URL"),
    liveness_url: str | None = typer.Option(None, "--liveness-url", help="Liveness service URL"),
    models_url: str | None = typer.Option(None, "--models-url", help="Models service URL"),
    tunnel_api_url: str | None = typer.Option(None, "--tunnel-api-url", help="Tunnel API URL"),
    oauth_metadata_url: str | None = typer.Option(None, "--oauth-metadata-url", help="OAuth metadata URL"),
    config_api_url: str | None = typer.Option(None, "--config-api-url", help="Shared config API URL"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show resolved URLs without writing configuration"),
):
    """Set and check cloud service URLs for a self-hosted deployment."""
    from snodo.cli.commands.cloud_base_url_cmd import cloud_set_base_url_command

    return cloud_set_base_url_command(
        url, lease_url=lease_url, liveness_url=liveness_url, models_url=models_url,
        tunnel_api_url=tunnel_api_url, oauth_metadata_url=oauth_metadata_url,
        config_api_url=config_api_url, dry_run=dry_run,
    )


@app.command(name="connect")
def cloud_connect(
    api_key: str = typer.Argument(..., help="Snodo cloud API key (starts with sndo_staging_ or sndo_live_)"),
):
    """Connect to snodo cloud and enable audit sync."""
    return cloud_connect_command(api_key)


@app.command(name="login")
def cloud_login(no_browser: bool = typer.Option(False, "--no-browser", help="Print the sign-in URL without opening a browser")):
    """Sign in to snodo cloud in a browser."""
    return cloud_login_command(no_browser=no_browser)


@app.command(name="disconnect")
def cloud_disconnect():
    """Disconnect from snodo cloud and disable sync."""
    return cloud_disconnect_command()


@app.command(name="logout")
def cloud_logout():
    """Sign out of snodo cloud and clear stored OAuth tokens."""
    return cloud_logout_command()


@app.command(name="status")
def cloud_status():
    """Show cloud connection and sync status."""
    return cloud_status_command()


@app.command(name="sync")
def cloud_sync(
    sync_all: bool = typer.Option(False, "--all", help="Sync all sessions for the current project"),
    session: str = typer.Option("", "--session", help="Sync a specific session by ID"),
    force: bool = typer.Option(False, "--force", "--retry", help="Force re-attempt sync for refused sessions"),
    include_mock: bool = typer.Option(False, "--include-mock", help="Include mock-coder sessions in this sync"),
):
    """Ship unsynced audit events to snodo cloud."""
    return cloud_sync_command(sync_all=sync_all, session_id=session, force=force, include_mock=include_mock)


@app.command(name="schema")
def cloud_schema(
    json_output: bool = typer.Option(
        False, "--json", help="Emit the cloud interface as JSON",
    ),
):
    """Publish the versioned engine-to-cloud payload schemas."""
    return cloud_schema_command(json_output=json_output)


def cloud_schema_command(json_output: bool = True) -> int:
    """Print the current schemas for the two cloud wire payloads."""
    from pydantic import TypeAdapter

    from snodo.infrastructure.cloud_interface import CLOUD_INTERFACE_VERSION
    from snodo.infrastructure.cloud_interface import (
        CLOUD_INTERFACE_V5, CLOUD_INTERFACE_V6, CLOUD_INTERFACE_V7,
        CLOUD_INTERFACE_V8, CLOUD_INTERFACE_V9, CLOUD_INTERFACE_V10,
        CLOUD_INTERFACE_V11, CLOUD_INTERFACE_V12, CLOUD_INTERFACE_V13,
        CLOUD_INTERFACE_V14, CLOUD_INTERFACE_V15, CLOUD_INTERFACE_V16,
    )
    from snodo.infrastructure.cloud_liveness import LivenessSnapshot, LivenessSnapshotV6
    from snodo.infrastructure.cloud_runs import run_record_payload_schema
    from snodo.infrastructure.liveness_shapes_v12 import LivenessSnapshotV12
    from snodo.infrastructure.liveness_shapes_v14 import LivenessSnapshotV14
    from snodo.infrastructure.liveness_shapes_v15 import (
        LivenessAnswer, LivenessNowReport, LivenessSnapshotV15,
    )
    from snodo.infrastructure.cloud_sync import (
        AuditIngestBatch, AuditIngestBatchV6, AuditIngestBatchV7,
        AuditIngestBatchV8, AuditIngestBatchV9, AuditIngestBatchV10,
        AuditIngestBatchV11,
    )

    publication = {
        "interface_version": CLOUD_INTERFACE_VERSION,
        "payloads": {
            "cloud_ingest": TypeAdapter(AuditIngestBatchV11).json_schema(),
            "cloud_liveness": TypeAdapter(LivenessSnapshotV15).json_schema(),
            "cloud_liveness_now": TypeAdapter(LivenessNowReport).json_schema(),
            "cloud_liveness_answer": TypeAdapter(LivenessAnswer).json_schema(),
            "run_record": run_record_payload_schema(),
        },
        "payloads_by_version": {
            str(CLOUD_INTERFACE_V5): {
                "cloud_ingest": TypeAdapter(AuditIngestBatch).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshot).json_schema(),
            },
            str(CLOUD_INTERFACE_V6): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV6).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV6).json_schema(),
            },
            str(CLOUD_INTERFACE_V7): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV7).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV6).json_schema(),
            },
            str(CLOUD_INTERFACE_V8): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV8).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV6).json_schema(),
            },
            str(CLOUD_INTERFACE_V9): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV9).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV6).json_schema(),
            },
            str(CLOUD_INTERFACE_V10): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV10).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV6).json_schema(),
            },
            str(CLOUD_INTERFACE_V11): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV11).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV6).json_schema(),
            },
            str(CLOUD_INTERFACE_V12): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV11).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV12).json_schema(),
            },
            str(CLOUD_INTERFACE_V13): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV11).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV12).json_schema(),
            },
            str(CLOUD_INTERFACE_V14): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV11).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV14).json_schema(),
            },
            str(CLOUD_INTERFACE_V15): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV11).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV15).json_schema(),
                "cloud_liveness_now": TypeAdapter(LivenessNowReport).json_schema(),
                "cloud_liveness_answer": TypeAdapter(LivenessAnswer).json_schema(),
            },
            str(CLOUD_INTERFACE_V16): {
                "cloud_ingest": TypeAdapter(AuditIngestBatchV11).json_schema(),
                "cloud_liveness": TypeAdapter(LivenessSnapshotV15).json_schema(),
                "cloud_liveness_now": TypeAdapter(LivenessNowReport).json_schema(),
                "cloud_liveness_answer": TypeAdapter(LivenessAnswer).json_schema(),
            },
        },
    }
    print(json.dumps(publication, indent=2, sort_keys=True))
    return 0


def cloud_connect_command(api_key: str) -> int:
    """Store the API key, replacing any active OAuth login, and enable sync."""
    if not _validate_key_format(api_key):
        print(
            "Error: Invalid API key format. Expected prefix 'sndo_staging_' or 'sndo_live_'.",
            file=sys.stderr,
        )
        return 1

    from snodo.config import ConfigManager
    from snodo.infrastructure.cloud_oauth_store import load_oauth_state

    oauth = load_oauth_state()
    replacing_oauth = bool(oauth.access_token or oauth.refresh_token)
    mgr = ConfigManager()
    mgr.set_value(("cloud", "api_key"), api_key)
    mgr.set_value(("cloud", "sync_enabled"), True)

    if replacing_oauth:
        # Reuse logout's best-effort revocation and unconditional local cleanup.
        cloud_logout_command()

    print("✓ Connected to snodo cloud.")
    print("  Audit sync enabled.")
    if replacing_oauth:
        print("  API key authentication is now in use.")
    return 0


NO_BROWSER_NOTICE = "No browser can be opened here; using the pasted-code sign-in."


def can_open_browser() -> bool:
    """Return whether a browser can likely be opened from this machine.

    An ssh session, or Linux without a display, cannot open one.
    """
    if any(
        os.environ.get(name)
        for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")
    ):
        return False
    is_linux = sys.platform.startswith("linux") or platform.system().lower() == "linux"
    if is_linux and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    return True


def _show_auth_url(url: str) -> None:
    print(url, flush=True)


def _read_pasted_code(prompt_text: str) -> str:
    text = str(prompt_text)
    question = text.rstrip()
    if question:
        print(question, flush=True)
    if getattr(input, "__module__", "") == "builtins" and getattr(input, "__name__", "") == "input":
        return input()
    return input(text)


def _pasted_receiver_kwargs(receive, redirect_uri: str) -> dict[str, object]:
    kwargs: dict[str, object] = {"redirect_uri": redirect_uri}
    try:
        parameters = inspect.signature(receive).parameters
    except (TypeError, ValueError):
        return kwargs
    if any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    ):
        kwargs["print_url"] = _show_auth_url
        kwargs["prompt"] = _read_pasted_code
        return kwargs
    if "print_url" in parameters:
        kwargs["print_url"] = _show_auth_url
    if "prompt" in parameters:
        kwargs["prompt"] = _read_pasted_code
    return kwargs


def cloud_login_command(*, no_browser: bool = False) -> int:
    """Complete the public-client OAuth flow and enable cloud sync."""
    from snodo.config import ConfigManager
    from snodo.infrastructure.cloud_oauth_client import CloudOAuthClient, CloudOAuthError, oauth_state, pkce_verifier
    from snodo.infrastructure.cloud_oauth_loopback import CloudOAuthLoopbackError, receive_authorization_code, receive_pasted_authorization_code
    from snodo.infrastructure.cloud_oauth_store import CloudOAuthState, load_oauth_state, save_oauth_state

    use_pasted = bool(no_browser)
    if not use_pasted and not can_open_browser():
        use_pasted = True
        print(NO_BROWSER_NOTICE)

    sensitive: list[str] = []

    def safe_reason(error: Exception) -> str:
        text = str(error)
        for secret in sensitive:
            if isinstance(secret, str) and secret:
                text = text.replace(secret, "[redacted]")
        return text[:200]

    try:
        mgr = ConfigManager()
        config = mgr.load()
        cloud = config.get("cloud", {}) if isinstance(config, dict) else {}
        previous = load_oauth_state()
        client = CloudOAuthClient(config)
        if getattr(client, "metadata_url", True) is None:
            print("Cloud sign-in is not configured: set `cloud.oauth_metadata_url` with `snodo cloud set-base-url --oauth-metadata-url <url>`.", file=sys.stderr)
            return 1
        client.discover()
        client_name = client.client_name
        client_id = previous.client_id
        newly_registered = client_id is None or previous.registered_client_name != client_name or (use_pasted and not previous.supports_code_redirect)
        if newly_registered:
            client_id = client.register_client()
        verifier = pkce_verifier()
        sensitive.append(verifier)
        state = oauth_state()
        def auth_url(redirect_uri: str) -> str:
            return client.authorization_url(client_id, redirect_uri, verifier, state)

        if use_pasted:
            redirect_uri = client.code_redirect_uri()
            code, actual_redirect_uri = receive_pasted_authorization_code(
                auth_url(redirect_uri),
                state,
                **_pasted_receiver_kwargs(receive_pasted_authorization_code, redirect_uri),
            )
        else:
            code, actual_redirect_uri = receive_authorization_code(auth_url, state)
        sensitive.append(code)
        tokens = client.exchange_code(client_id, code, actual_redirect_uri, verifier)
        refresh_token = tokens.get("refresh_token")
        if isinstance(refresh_token, str) and refresh_token:
            sensitive.append(refresh_token)
        access_token = tokens.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise CloudOAuthError("OAuth token response did not include an access token")
        sensitive.append(access_token)
        expires_in = tokens.get("expires_in")
        expires_at = time.time() + expires_in if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) else None
        save_oauth_state(CloudOAuthState(
            client_id=client_id,
            access_token=access_token,
            refresh_token=refresh_token if isinstance(refresh_token, str) else None,
            expires_at=expires_at,
            scope=tokens.get("scope") if isinstance(tokens.get("scope"), str) else None,
            registered_client_name=client_name,
            supports_code_redirect=previous.supports_code_redirect or newly_registered,
        ))
        mgr.set_value(("cloud", "sync_enabled"), True)
        account = _oauth_account_label(access_token)
        message = f"✓ Signed in to snodo cloud{f' as {account}' if account else ''}; audit sync enabled."
        print(message)
        if cloud.get("api_key"):
            print("OAuth is now in use. Run `snodo cloud connect <api_key>` to switch back to API-key authentication.")
        return 0
    except KeyboardInterrupt:
        print("Cloud sign-in was cancelled.", file=sys.stderr)
        return 1
    except CloudOAuthLoopbackError as err:
        text = str(err).lower()
        if "timed out" in text:
            print("Cloud sign-in timed out. Run `snodo cloud login` and complete the browser prompt.", file=sys.stderr)
        elif "authorization server returned an error" in text:
            print("Cloud sign-in was denied. Run `snodo cloud login` to try again.", file=sys.stderr)
        elif "state did not match" in text:
            print("Cloud sign-in code state did not match. Copy the complete code#state value and try again.", file=sys.stderr)
        else:
            print("Cloud sign-in failed. Run `snodo cloud login` to try again.", file=sys.stderr)
        print(f"Reason: {safe_reason(err)}", file=sys.stderr)
        return 1
    except Exception as err:
        reason = str(err).lower()
        if "network" in reason or "unreachable" in reason:
            print("Cloud sign-in server is unreachable. Check your connection and try again.", file=sys.stderr)
        elif isinstance(err, CloudOAuthError):
            print("Cloud sign-in failed. See the reason below, then run `snodo cloud login` again.", file=sys.stderr)
        else:
            print("Cloud sign-in failed. Check your connection and try `snodo cloud login` again.", file=sys.stderr)
        if isinstance(err, CloudOAuthError):
            print(f"Reason: {safe_reason(err)}", file=sys.stderr)
        return 1


def _oauth_account_label(access_token: str) -> str:
    """Extract a non-secret account/org label from JWT claims without verification."""
    try:
        import jwt
        claims = jwt.decode(access_token, options={"verify_signature": False, "verify_exp": False})
        for key in ("organization_name", "org_name", "organization", "org", "email", "name"):
            value = claims.get(key)
            if isinstance(value, str) and value:
                return value
    except Exception:
        return ""
    return ""


def _oauth_org_id(access_token: str) -> str:
    """Read only the displayable org_id claim from a JWT payload, without verification."""
    try:
        parts = access_token.split(".")
        if len(parts) != 3:
            return ""
        payload = parts[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        value = claims.get("org_id") if isinstance(claims, dict) else None
        return value if isinstance(value, str) and value else ""
    except (ValueError, TypeError, UnicodeError):
        return ""


def _format_oauth_expiry(
    expires_at: float | None, *, now: float | None = None, refresh_failed: bool = False,
) -> str:
    """Format OAuth expiry in UTC and report its remaining lifetime."""
    if expires_at is None:
        return "unknown"
    try:
        expiry = datetime.fromtimestamp(expires_at, tz=timezone.utc)
    except (ValueError, OSError, OverflowError):
        return "unknown"
    current = time.time() if now is None else now
    remaining = expires_at - current
    if remaining <= 0:
        if refresh_failed:
            return f"{expiry:%Y-%m-%d %H:%M:%S UTC} (expired; run snodo cloud login to refresh it)"
        return f"{expiry:%Y-%m-%d %H:%M:%S UTC} (expired; next sync will refresh it)"
    seconds = int(remaining)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    duration = " ".join(
        f"{value}{unit}" for value, unit in ((hours, "h"), (minutes, "m"), (seconds, "s")) if value
    ) or "less than 1s"
    return f"{expiry:%Y-%m-%d %H:%M:%S UTC} (in {duration})"


def cloud_disconnect_command() -> int:
    """Clear cloud API key and OAuth login, and disable sync."""
    from snodo.config import ConfigManager
    from snodo.infrastructure.cloud_oauth_store import clear_oauth_state, load_oauth_state

    oauth_state = load_oauth_state()
    mgr = ConfigManager()
    mgr.set_value(("cloud", "api_key"), "")
    mgr.set_value(("cloud", "sync_enabled"), False)
    clear_oauth_state()

    print("Disconnected from snodo cloud.")
    if oauth_state.has_refresh_token():
        config = mgr.load()
        from snodo.infrastructure.cloud_oauth_client import CloudOAuthClient
        if getattr(CloudOAuthClient(config), "metadata_url", True) is None:
            print("Cloud token revocation was skipped because no sign-in server is configured.")
    return 0


def cloud_logout_command() -> int:
    """Best-effort revoke the refresh token, then always clear local OAuth tokens."""
    from snodo.config import ConfigManager
    from snodo.infrastructure.cloud_oauth_client import CloudOAuthClient
    from snodo.infrastructure.cloud_oauth_store import clear_oauth_state, load_oauth_state

    state = load_oauth_state()
    revoked = False
    revoke_attempted = False
    skipped_unconfigured = False
    if state.has_refresh_token() and state.client_id:
        try:
            config = ConfigManager().load()
            client = CloudOAuthClient(config)
            if getattr(client, "metadata_url", True) is None:
                skipped_unconfigured = True
            else:
                revoke_attempted = True
                metadata = client.discover()
                if metadata.revocation_endpoint:
                    client.revoke(state.client_id, state.refresh_token)
                    revoked = True
        except Exception:
            print("Cloud token revocation failed; local sign-out is complete.")
            clear_oauth_state()
            return 0
    clear_oauth_state()
    print("Signed out of snodo cloud.")
    if skipped_unconfigured:
        print("Cloud token revocation was skipped because no sign-in server is configured.")
    elif revoke_attempted and not revoked:
        print("Cloud token revocation was unavailable or failed; local sign-out is complete.")
    return 0


def cloud_status_command() -> int:
    """Show cloud connection and sync state."""
    from snodo.cli.spinner import wave_while_silent
    from snodo.config import ConfigManager
    from snodo.infrastructure.cloud_sync import CloudSyncState

    mgr = ConfigManager()
    config = mgr.load()
    cloud = config.get("cloud", {}) if isinstance(config, dict) else {}

    api_key = cloud.get("api_key", "")
    sync_enabled = cloud.get("sync_enabled", False)
    from snodo.infrastructure.cloud_oauth_store import load_oauth_state
    oauth = load_oauth_state()
    refresh_failed = False
    if oauth.access_token and oauth.expires_at is not None and oauth.expires_at <= time.time():
        from snodo.infrastructure.cloud_credentials import safe_cloud_sync_credential

        credential, is_oauth = safe_cloud_sync_credential(config)
        refresh_failed = credential is None or not is_oauth
        oauth = load_oauth_state()
    has_oauth = bool(oauth.access_token or oauth.refresh_token)
    has_api_key = isinstance(api_key, str) and bool(api_key.strip())
    auth_method = "OAuth login" if has_oauth else "API key" if has_api_key else "none"

    print(f"Snodo cloud: {'connected' if auth_method != 'none' else 'not connected'}")
    print(f"  Authentication: {auth_method}")
    if has_oauth:
        print(f"  Access token expires: {_format_oauth_expiry(oauth.expires_at, refresh_failed=refresh_failed)}")
        if refresh_failed and has_api_key:
            print("  Cloud sync can use the configured API key; run snodo cloud login to restore OAuth.")
        print(f"  Refresh token present: {'yes' if oauth.has_refresh_token() else 'no'}")
        org_id = _oauth_org_id(oauth.access_token) if oauth.access_token else ""
        print(f"  Account/organisation: {org_id or 'unknown'}")
    if has_oauth and has_api_key:
        print("  OAuth login takes priority over the API key.")
    from snodo.cli.commands.cloud_status import cloud_url_status_lines
    for line in cloud_url_status_lines(config):
        print(line)
    print(f"  Sync:       {'enabled' if sync_enabled else 'disabled'}")
    if auth_method == "none":
        print("  Run: snodo cloud connect <api_key> or snodo cloud login")

    with wave_while_silent("reading sync state"):
        state = CloudSyncState()
        summary = state.get_summary()
        from snodo.cli.commands.cloud_status import cursor_label, local_unsent_counts
        local_counts = local_unsent_counts(summary)
    if summary:
        print()
        print("Sync status per session and project:")
        for sid, info in sorted(summary.items()):
            if not sid:
                print(
                    "  legacy global refusal entry: ignored (refusals are per-session); "
                    "remove the empty-key entry from ~/.snodo/cloud_sync.json if desired."
                )
                continue
            seq = cursor_label(info)
            at = info.get("last_synced_at", 0)
            ts = _format_ts(at) if at else "never"
            pending = info.get("pending_count", 0)
            last_attempt = info.get("last_attempt_at", 0)
            last_attempt_ts = _format_ts(last_attempt) if last_attempt else "never"
            last_error = info.get("last_error")
            display_id = f"project (sessionless) [{sid.removeprefix('project:')}]" if sid.startswith("project:") else sid
            if state.is_refused(sid):
                reason = info.get("refused_reason", "refused by server")
                rng = info.get("refused_range")
                range_str = f"seq {rng[0]}-{rng[1]}" if rng else "unknown range"
                print(f"  {display_id}:  BLOCKED (refused: {reason}, {range_str})  last_seq={seq}  synced_at={ts}")
                print(f"    pending_last_attempt={pending}  clear with `snodo cloud sync --all --force`;")
                print("    fix the refused request or retry explicitly to resume.")
            elif info.get("refused"):
                reason = info.get("refused_reason", "previous response")
                status = info.get("refused_status_code", "unknown status")
                print(
                    f"  {display_id}:  RECHECK (old non-terminal refusal HTTP {status}: {reason}); "
                    f"sync will retry; pending_last_attempt={pending}"
                )
            else:
                print(f"  {display_id}:  last_seq={seq}  synced_at={ts}")
                print(f"    pending_last_attempt={pending}  last_attempt={last_attempt_ts}")
            if sid in local_counts:
                unsent, local_head = local_counts[sid]
                print(f"    unsent={unsent} (local chain at {local_head})")
            if last_error:
                print(f"    last_error: {last_error}")
            liveness_at = info.get("last_liveness_push_at")
            print(f"    last_liveness_push: {_format_ts(liveness_at) if liveness_at else 'never'}")
            if info.get("last_liveness_error"):
                print(f"    last_liveness_error: {info['last_liveness_error']}")
            if info.get("liveness_failure_count"):
                print(f"    liveness_failures: {info['liveness_failure_count']}")
    else:
        print()
        print("No sessions synced yet.")

    return 0


def _validate_key_format(key: str) -> bool:
    """Validate snodo cloud API key format."""
    return key.startswith("sndo_staging_") or key.startswith("sndo_live_")


def _format_ts(ts: float) -> str:
    """Format a unix timestamp for display."""
    import time as _time
    try:
        return _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime(ts))
    except (ValueError, OSError):
        return "unknown"


def cloud_sync_command(sync_all: bool = False, session_id: str = "", force: bool = False, include_mock: bool = False) -> int:
    """Sync audit events to snodo cloud for one or more sessions.

    --all: sync all sessions and sessionless audit events for the current project
    --session <id>: sync a specific session
    --force / --retry: force re-attempt sync for refused sessions
    --include-mock: include mock-coder sessions in this invocation
    (no flags): sync the current active session
    """
    from snodo.config import ConfigManager, get_cloud_ingest_url, get_cloud_lease_url
    from snodo.infrastructure.paths import require_project_root
    from snodo.infrastructure.cloud_sync import CloudSyncDispatcher
    from snodo.infrastructure.cloud_credentials import safe_cloud_sync_credential
    from snodo.infrastructure.audit import AuditLog, AuditError

    mgr = ConfigManager()
    config = mgr.load()
    api_key, oauth = safe_cloud_sync_credential(config)
    api_url = get_cloud_ingest_url(config)
    lease_url = get_cloud_lease_url(config)

    if not api_key:
        print("Error: Not connected to snodo cloud.", file=sys.stderr)
        print("  Run: snodo cloud login or snodo cloud connect <api_key>", file=sys.stderr)
        return 1

    project_root = require_project_root()

    from snodo.infrastructure.session import SessionManager
    from snodo.infrastructure.state import read_state

    session_mgr = SessionManager()

    # Resolve which sessions to sync
    sessions_to_sync: list = []

    if session_id:
        try:
            session = session_mgr.load_session(session_id)
        except FileNotFoundError:
            # An audited-but-missing session id is evidence the audit log (a
            # property of the project) and the session store (a property of the
            # snodo home) have diverged — e.g. the session was created under a
            # different SNODO_HOME. Say so, or the operator cannot sync a
            # session the audit chain says ran.
            audited = session_mgr.is_audited_but_missing(
                session_id, project_root,
            )
            if audited:
                print(
                    f"Error: Session {session_id} is cited by the audit log but "
                    f"has no file under {session_mgr.sessions_dir}.",
                    file=sys.stderr,
                )
                print(
                    "  It was likely created under a different SNODO_HOME, so "
                    "its events cannot be synced from this store.",
                    file=sys.stderr,
                )
                return 1
            print(f"Error: Session not found: {session_id}", file=sys.stderr)
            return 1
        sessions_to_sync = [session]

    elif sync_all:
        sessions_to_sync = session_mgr.list_sessions(project_root=project_root)

    else:
        # Active session for current mode
        state = read_state(project_root)
        mode = state.current_mode
        session = None
        if mode:
            session = session_mgr.get_active_session(mode, project_root)
        if session is not None:
            sessions_to_sync = [session]

    dispatcher = CloudSyncDispatcher()
    total_synced = 0
    total_failed = 0
    total_partial = 0

    for session in sessions_to_sync:
        sid = session.session_id
        proot = session.project_root

        audit_path = str(Path(proot) / ".snodo" / "audit.log")
        try:
            audit_log = AuditLog(audit_path)
        except AuditError as err:
            print(f"  {sid}  ✗ corrupt audit log: {err}")
            total_failed += 1
            continue

        result = dispatcher.sync(
            sid, proot, audit_log, api_key, api_url,
            force=force, lease_url=lease_url, oauth=oauth, config=config,
        )

        if include_mock:
            from snodo.infrastructure.cloud_liveness import request_liveness_push
            request_liveness_push(sid, proot, force=True, config=config, include_mock=True)

        if result.get("refused"):
            reason = result.get("reason", "refused by server")
            pending = result.get("pending", 0)
            if result.get("synced", 0):
                print(
                    f"  {sid}  PARTIAL: {result['synced']} events synced; refusal: {reason}; "
                    f"{pending} event(s) pending. Retry with `snodo cloud sync --session {sid} --force`."
                )
                total_synced += result["synced"]
                total_partial += 1
            else:
                print(
                    f"  {sid}  BLOCKED (refused: {reason}); {pending} event(s) pending. "
                    f"Clear with `snodo cloud sync --session {sid} --force`."
                )
            total_failed += 1
        elif result["synced"] > 0:
            print(f"  {sid}  ✓ {result['synced']} events synced")
            total_synced += result["synced"]
        elif result.get("failed"):
            reason = result.get("reason")
            suffix = f": {reason}" if reason else ""
            print(f"  {sid}  ✗ sync failed{suffix}; {result.get('pending', 0)} event(s) pending. Retry with `snodo cloud sync --session {sid}`.")
            total_failed += 1
        else:
            print(f"  {sid}  — no new events")

    # Sessionless events only have a local project cursor; ``project:<id>`` is
    # not a valid server session_id. Never send that synthetic key over wire.
    if not sessions_to_sync and not session_id:
        from snodo.infrastructure.audit import AuditLog, AuditError
        from snodo.infrastructure.cloud_sync import _pending_count

        project_audit_path = str(Path(project_root) / ".snodo" / "audit.log")
        try:
            project_audit = AuditLog(project_audit_path)
        except AuditError as err:
            print(f"  project (sessionless)  ✗ corrupt audit log: {err}")
            total_failed += 1
        else:
            pending = _pending_count(project_audit, "")
            if pending:
                print(f"  project (sessionless)  — skipped {pending} event(s): cloud requires a session id")
            else:
                print("  project (sessionless)  — no new events")

    if total_synced > 0 or total_failed > 0:
        print()
        scope = f"{len(sessions_to_sync)} session(s)" if sessions_to_sync else "the project"
        print(f"Synced {total_synced} events across {scope}.")
        if total_failed:
            print(f"  {total_failed} session(s) had failures; partial progress: {total_partial}.")

    return 0 if total_failed == 0 else 1
