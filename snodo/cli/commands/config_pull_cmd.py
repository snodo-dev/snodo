"""Pull a shared config from the snodo cloud into the user config.

FILE: snodo/cli/commands/config_pull_cmd.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import typer
import yaml

from snodo import cloud_urls, config_store
from snodo.cloud_urls import resolve_cloud_urls
from snodo.config_pull import (
    build_config,
    changes_to_confirm,
    dropped_names,
    missing_keys,
    unchecked_command_keys,
)
from snodo.config_store import (
    CONFIG_READ_ERROR,
    ConfigEtagMismatch,
    ConfigStoreError,
    backup_config,
    read_config_file,
    write_config,
)
from snodo.config_validation import validate_config_text
from snodo.infrastructure import cloud_config_client, cloud_credentials
from snodo.infrastructure.cloud_config_client import CloudConfigError, fetch_shared_config
from snodo.infrastructure.cloud_credentials import resolve_cloud_credential

_ORIGINAL_STORE_FUNCS = {
    "read_config_file": read_config_file,
    "backup_config": backup_config,
    "write_config": write_config,
}
_ORIGINAL_EXTERNAL_FUNCS = {
    "resolve_cloud_urls": (resolve_cloud_urls, cloud_urls, "resolve_cloud_urls"),
    "resolve_cloud_credential": (
        resolve_cloud_credential,
        cloud_credentials,
        "resolve_cloud_credential",
    ),
    "fetch_shared_config": (
        fetch_shared_config,
        cloud_config_client,
        "fetch_shared_config",
    ),
}


def _store(name: str):
    """Resolve a config-store helper, honoring patches on either module."""
    local = globals()[name]
    if local is not _ORIGINAL_STORE_FUNCS[name]:
        return local
    return getattr(config_store, name)


def _external(name: str):
    """Resolve a cloud helper, honoring patches on either module."""
    local = globals()[name]
    original, module, attr = _ORIGINAL_EXTERNAL_FUNCS[name]
    if local is not original:
        return local
    return getattr(module, attr)


def _current_mapping(text: str) -> dict[str, Any] | None:
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        return None
    return loaded


def _dump(config: dict[str, Any]) -> str:
    return yaml.safe_dump(config, default_flow_style=False, sort_keys=False)


def _print_findings(findings: list[dict[str, str]]) -> None:
    for finding in findings:
        print(
            f"{finding['path']} ({finding['section']}): "
            f"{finding['message']} Hint: {finding['hint']}"
        )


def _literal_key_names(current: dict[str, Any]) -> list[tuple[str, str]]:
    """Return (kind, name) for literal keys in the old config, never the key."""
    found: list[tuple[str, str]] = []
    for section, kind in (("providers", "provider"), ("credentials", "credential")):
        entries = current.get(section)
        if not isinstance(entries, dict):
            continue
        for name in sorted(entries, key=str):
            entry = entries[name]
            if not isinstance(entry, dict):
                continue
            key = entry.get("api_key")
            if (
                isinstance(key, str)
                and key.strip()
                and not key.strip().startswith("@keys/")
            ):
                found.append((kind, str(name)))
    return found


def _dropped_line(dropped: dict[str, list[str]]) -> str:
    parts: list[str] = []
    if dropped.get("providers"):
        parts.append("providers: " + ", ".join(dropped["providers"]))
    if dropped.get("credentials"):
        parts.append("credentials: " + ", ".join(dropped["credentials"]))
    return "Dropped " + "; ".join(parts) + "."


def _unchecked_line(unchecked: dict[str, list[str]]) -> str:
    parts: list[str] = []
    if unchecked.get("providers"):
        parts.append("providers: " + ", ".join(unchecked["providers"]))
    if unchecked.get("credentials"):
        parts.append("credentials: " + ", ".join(unchecked["credentials"]))
    return (
        "Keys from command references were not checked for "
        + "; ".join(parts)
        + ". Run `snodo models --check` to check them."
    )


def _write_out(path: Path, text: str) -> int:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"Error: {path} already exists; nothing was written.", file=sys.stderr)
        return 1
    except OSError:
        print(f"Error: {path} could not be written.", file=sys.stderr)
        return 1
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        try:
            path.unlink()
        except OSError:
            pass
        print(f"Error: {path} could not be written.", file=sys.stderr)
        return 1
    print(f"Wrote {path}")
    return 0


def config_pull_command(
    named_config: str | None = None,
    out: str | None = None,
    yes: bool = False,
) -> int:
    """Fetch a shared config and replace config.yml after confirmation and backup."""
    try:
        current_file = _store("read_config_file")()
    except (ConfigStoreError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    current = _current_mapping(current_file.text)
    if current is None:
        print(f"Error: {CONFIG_READ_ERROR}", file=sys.stderr)
        return 1

    out_path: Path | None = None
    if out is not None:
        out_path = Path(out).expanduser()
        if out_path.exists() or out_path.is_symlink():
            print(f"Error: {out_path} already exists; nothing was written.", file=sys.stderr)
            return 1

    url = _external("resolve_cloud_urls")(current)["config"]["url"]
    if not url:
        print(
            "Error: this cloud deployment has no shared config address; "
            "run `snodo cloud discover <url>` or set `cloud.config_api_url` "
            "with `snodo cloud set-base-url --config-api-url <url>`.",
            file=sys.stderr,
        )
        return 1

    try:
        credential, is_oauth = _external("resolve_cloud_credential")(current)
    except Exception:
        credential, is_oauth = None, True
    if not is_oauth:
        reason = (
            "an API key cannot pull a shared config"
            if credential
            else "not signed in to the snodo cloud"
        )
        print(f"Error: {reason}; run `snodo cloud login`.", file=sys.stderr)
        return 1
    if not isinstance(credential, str) or not credential.strip():
        print(
            "Error: not signed in to the snodo cloud; run `snodo cloud login`.",
            file=sys.stderr,
        )
        return 1

    try:
        if named_config is None:
            shared = _external("fetch_shared_config")(url, credential)
        else:
            shared = _external("fetch_shared_config")(url, credential, name=named_config)
    except CloudConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print("Error: Cloud config request failed.", file=sys.stderr)
        return 1

    if isinstance(shared, dict):
        document = dict(shared)
        shared_name = named_config or "default"
    else:
        document = shared.document
        shared_name = getattr(shared, "name", None) or (named_config or "default")

    if out_path is not None:
        text = _dump(document)
        findings = validate_config_text(text)
        if findings:
            _print_findings(findings)
            return 1
        return _write_out(out_path, text)

    new_config = build_config(document, current)
    text = _dump(new_config)
    findings = validate_config_text(text)
    if findings:
        _print_findings(findings)
        return 1

    if new_config == current:
        print("Configuration is unchanged; nothing was written.")
        return 0

    dropped = dropped_names(new_config, current)
    if dropped:
        print(_dropped_line(dropped))
    changes = changes_to_confirm(new_config, current)
    if changes or dropped:
        if changes:
            print("Changes to confirm:")
            for change in changes:
                print(f"  {change['path']}: {change['text']}")
        if not yes:
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                print(
                    "Error: confirmation is needed at a terminal; "
                    "use --yes to accept the changes.",
                    file=sys.stderr,
                )
                return 1
            try:
                answer = input("Replace config.yml with the shared config? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = ""
            if answer not in {"y", "yes"}:
                print("Cancelled; nothing was written.", file=sys.stderr)
                return 1

    try:
        backup_name = _store("backup_config")(kept=True)
    except (ConfigStoreError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        _store("write_config")(current_file.etag, text)
    except ConfigEtagMismatch as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (ConfigStoreError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if backup_name:
        print(f"Backup: {backup_name}")
    print(f"Config: {shared_name}")
    if backup_name:
        for kind, name in _literal_key_names(current):
            print(
                f"The backup holds the key written directly in the old file "
                f"for {kind} {name}."
            )
    missing = missing_keys(new_config)
    unchecked = unchecked_command_keys(new_config)
    if missing:
        print("Missing key files and environment variables: " + ", ".join(missing))
    if unchecked:
        print(_unchecked_line(unchecked))
    if not missing and not unchecked:
        print("No key files or environment variables are missing.")
    return 0


def config_pull(
    named_config: str | None = typer.Option(
        None,
        "--named-config",
        help="Name of the shared config to pull; defaults to the organisation's default config",
    ),
    out: str | None = typer.Option(
        None,
        "--out",
        help="Write the validated config to this new file instead of config.yml",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        help="Accept changes without asking for confirmation",
    ),
):
    """Pull a shared config from the snodo cloud into config.yml."""
    code = config_pull_command(named_config=named_config, out=out, yes=yes)
    if code:
        raise typer.Exit(code=code)
    return 0
