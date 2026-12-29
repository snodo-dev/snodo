"""Pull a shared config from the snodo cloud into the user config.

FILE: snodo/cli/commands/config_pull_cmd.py
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import typer
import yaml

from snodo import cloud_urls, config_store
from snodo import config_pull as _config_pull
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
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_KEY_FILE_REF_RE = re.compile(r"@keys/([A-Za-z0-9][A-Za-z0-9_.-]*)\.key\Z")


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


def _printable_text(value: Any) -> str:
    """Escape anything a terminal could interpret as a control character."""
    text = str(value)
    pieces: list[str] = []
    for char in text:
        if char.isprintable():
            pieces.append(char)
        else:
            pieces.append(char.encode("unicode_escape", errors="backslashreplace").decode("ascii"))
    return "".join(pieces)


def _key_entries(config: Any) -> list[Mapping[str, Any]]:
    if not isinstance(config, Mapping):
        return []
    entries: list[Mapping[str, Any]] = []
    for section_name in ("providers", "credentials"):
        section = config.get(section_name)
        if not isinstance(section, Mapping):
            continue
        for name in sorted(section, key=str):
            entry = section.get(name)
            if isinstance(entry, Mapping):
                entries.append(entry)
    return entries


def _active_key_source(entry: Any) -> tuple[str, str] | None:
    """Return the active key source kind and target, without revealing a key."""
    if not isinstance(entry, Mapping):
        return None
    api_key = entry.get("api_key")
    if isinstance(api_key, str) and api_key:
        return "literal", api_key
    api_key_ref = entry.get("api_key_ref")
    if isinstance(api_key_ref, str) and api_key_ref:
        raw = api_key_ref.strip()
        scheme, separator, target = raw.partition(":")
        target = target.strip()
        if not separator:
            return "invalid", raw
        if scheme == "env" and _ENV_NAME_RE.fullmatch(target):
            return "env", target
        if scheme == "command" and target:
            return "command", target
        return "invalid", raw
    api_key_env = entry.get("api_key_env")
    if isinstance(api_key_env, str) and api_key_env:
        if _ENV_NAME_RE.fullmatch(api_key_env):
            return "env", api_key_env
        return "invalid", api_key_env
    return None


def _command_program(target: str) -> str | None:
    """Return only the program named by a command reference, never its arguments."""
    try:
        parts = shlex.split(target)
    except ValueError:
        return None
    if not parts:
        return None
    program = parts[0].strip()
    return program or None


def missing_command_programs(config: Any) -> dict[str, int]:
    """Return missing command programs mapped to how many keys use each.

    A program is checked for existence with :func:`shutil.which`; no command
    from the shared config is run and nothing is printed.
    """
    missing: dict[str, int] = {}
    for entry in _key_entries(config):
        source = _active_key_source(entry)
        if source is None or source[0] != "command":
            continue
        program = _command_program(source[1])
        if program is not None and shutil.which(program) is not None:
            continue
        label = program if program is not None else "[invalid]"
        missing[label] = missing.get(label, 0) + 1
    return dict(sorted(missing.items()))


def _key_source_readable(entry: Any) -> bool | None:
    """Whether a key source can be read here; None when the entry has no key."""
    source = _active_key_source(entry)
    if source is None:
        return None
    kind, value = source
    if kind == "literal":
        if value.startswith("@keys/"):
            match = _KEY_FILE_REF_RE.fullmatch(value)
            if match is None:
                return False
            try:
                return _config_pull.provider_file(match.group(1)).exists()
            except (OSError, ValueError):
                return True
        return bool(value.strip())
    if kind == "env":
        return bool(os.environ.get(value))
    if kind == "command":
        program = _command_program(value)
        return program is not None and shutil.which(program) is not None
    return False


def _no_readable_key(config: Any) -> bool:
    total = 0
    readable = 0
    for entry in _key_entries(config):
        state = _key_source_readable(entry)
        if state is None:
            continue
        total += 1
        if state:
            readable += 1
    return total > 0 and readable == 0


def _program_label(program: str) -> str:
    if program == "security":
        return "the macOS Keychain (`security`)"
    return f"`{_printable_text(program)}`"


def _missing_program_lines(missing: dict[str, int]) -> list[str]:
    if not missing:
        return []
    count = sum(missing.values())
    subject = "key comes" if count == 1 else "keys come"
    labels = [_program_label(program) for program in missing]
    if len(labels) == 1:
        line = f"{count} {subject} from a program that is not here: {labels[0]}."
    else:
        line = (
            f"{count} {subject} from programs that are not here: "
            + ", ".join(labels)
            + "."
        )
    return [
        line,
        "Store those keys on this computer with `snodo config add`, "
        "or take another config.",
    ]


def _names_model(current: Mapping[str, Any]) -> bool:
    for key in ("model", "default_model"):
        value = current.get(key)
        if isinstance(value, str) and value.strip():
            return True
    llm = current.get("llm")
    if isinstance(llm, Mapping):
        for role in ("coder", "validator", "validator_llm", "classifier"):
            section = llm.get(role)
            if isinstance(section, Mapping):
                value = section.get("model")
                if isinstance(value, str) and value.strip():
                    return True
        recon = llm.get("recon")
        if isinstance(recon, Mapping) and recon.get("models"):
            return True
    return False


def _is_unconfigured(current_file: Any, current: Mapping[str, Any]) -> bool:
    if not current_file.text.strip():
        return True
    providers = current.get("providers")
    if isinstance(providers, Mapping) and providers:
        return False
    return not _names_model(current)


def _section_model(section: Any) -> str | None:
    if not isinstance(section, Mapping):
        return None
    value = section.get("model")
    if isinstance(value, str) and value.strip():
        return _printable_text(value.strip())
    return None


def _recon_model(llm: Mapping[str, Any], default: str) -> str:
    recon = llm.get("recon")
    if isinstance(recon, Mapping):
        models = recon.get("models")
        if isinstance(models, list):
            names: list[str] = []
            for entry in models:
                if isinstance(entry, str) and entry.strip():
                    names.append(_printable_text(entry.strip()))
                elif isinstance(entry, Mapping):
                    model = entry.get("model")
                    if isinstance(model, str) and model.strip():
                        names.append(_printable_text(model.strip()))
            if names:
                return ", ".join(names)
    return default


def _summary_lines(config: Any) -> list[str]:
    source = config if isinstance(config, Mapping) else {}
    default = "(not set)"
    for key in ("default_model", "model"):
        value = source.get(key)
        if isinstance(value, str) and value.strip():
            default = _printable_text(value.strip())
            break
    llm_value = source.get("llm")
    llm: Mapping[str, Any] = llm_value if isinstance(llm_value, Mapping) else {}
    coder = _section_model(llm.get("coder")) or default
    validator = (
        _section_model(llm.get("validator"))
        or _section_model(llm.get("validator_llm"))
        or default
    )
    classifier = _section_model(llm.get("classifier")) or default
    recon = _recon_model(llm, default)
    providers_value = source.get("providers")
    providers: Mapping[str, Any] = (
        providers_value if isinstance(providers_value, Mapping) else {}
    )
    names = ", ".join(
        _printable_text(str(name)) for name in sorted(providers, key=str)
    )
    if not names:
        names = "(none)"
    return [
        "Changes to confirm:",
        f"  model: {default}",
        f"  coder: {coder}",
        f"  validator: {validator}",
        f"  classifier: {classifier}",
        f"  recon: {recon}",
        f"  providers: {names}",
    ]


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
    unconfigured = _is_unconfigured(current_file, current)
    if changes and not unconfigured:
        print("Changes to confirm:")
        for change in changes:
            print(f"  {change['path']}: {change['text']}")
    elif unconfigured:
        for line in _summary_lines(new_config):
            print(line)
    for line in _missing_program_lines(missing_command_programs(new_config)):
        print(line)
    if _no_readable_key(new_config):
        print(
            "No key in the shared config can be read on this computer, "
            "so no model will answer."
        )
    if changes or dropped:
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
