"""Compare a pulled shared config with the local config before writing it.

The functions here are pure: they do not use the network, write files, print,
or run commands. The pulled document is data from another person, so its text
is treated as untrusted until made printable.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from snodo.provider_key_files import provider_file

__all__ = [
    "build_config",
    "changes_to_confirm",
    "dropped_names",
    "missing_keys",
    "unchecked_command_keys",
]

_KEY_WRITTEN = "a key written in the file"
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_KEY_FILE_REF_RE = re.compile(r"@keys/([A-Za-z0-9][A-Za-z0-9_.-]*)\.key\Z")
_ADDRESS_FIELDS = ("base_url", "decision_url", "models_endpoint")
_PROVIDER_SCALAR_FIELDS = (*_ADDRESS_FIELDS, "litellm_provider")
_HIDDEN = "***"


def _printable(value: str) -> str:
    """Escape anything a terminal could interpret as a control character."""
    pieces: list[str] = []
    for char in value:
        if char.isprintable():
            pieces.append(char)
        else:
            pieces.append(char.encode("unicode_escape", errors="backslashreplace").decode("ascii"))
    return "".join(pieces)


def _path(*parts: Any) -> str:
    return ".".join(_printable(str(part)) for part in parts)


def _malformed_address(text: str) -> str:
    """Show the readable prefix, hiding anything after an address delimiter."""
    cuts = [text.find(char) for char in ("@", "?", "#") if char in text]
    if not cuts:
        return text
    cut = min(cuts)
    prefix = text[:cut]
    delimiter = text[cut]
    if delimiter == "@":
        scheme_sep = prefix.find("://")
        start = scheme_sep + 3 if scheme_sep != -1 else prefix.rfind("/") + 1
        if ":" in prefix[start:]:
            prefix = prefix[:start] + _HIDDEN
    return f"{prefix}{delimiter}{_HIDDEN}"


def _redacted_query(query: str) -> str:
    pieces: list[str] = []
    for part in query.split("&"):
        name, separator, _value = part.partition("=")
        pieces.append(f"{name}={_HIDDEN}" if separator else _HIDDEN)
    return "&".join(pieces)


def _address_text(value: str) -> str:
    """Return an address safe to show: hide credentials, query values and fragment."""
    text = _printable(value)
    try:
        parsed = urlsplit(text)
        hostname = parsed.hostname
    except (ValueError, UnicodeError):
        return _malformed_address(text)
    if not parsed.scheme or not parsed.netloc or not hostname:
        return _malformed_address(text)

    netloc = parsed.netloc
    has_userinfo = "@" in netloc
    if has_userinfo:
        netloc = f"{_HIDDEN}@{netloc.rpartition('@')[2]}"
    has_query = bool(parsed.query)
    query = _redacted_query(parsed.query) if has_query else ""
    has_fragment = "#" in text
    fragment = _HIDDEN if has_fragment else ""
    if not (has_userinfo or has_query or has_fragment):
        return text
    return urlunsplit((parsed.scheme, netloc, parsed.path, query, fragment))


def _mapping(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _section(mapping: Mapping, name: str) -> Mapping:
    return _mapping(mapping.get(name))


def _field(entry: Any, name: str, default: Any) -> Any:
    if not isinstance(entry, Mapping):
        return default
    value = entry.get(name, default)
    return default if value is None else value


def _same(left: Any, right: Any) -> bool:
    try:
        return bool(left == right)
    except Exception:
        return left is right


def _present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value != ""
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def _scalar_text(value: Any, *, address: bool = False) -> str:
    if value is None:
        return "(not set)"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        if not value:
            return "(empty)"
        return _address_text(value) if address else _printable(value)
    if isinstance(value, (int, float)):
        return _printable(str(value))
    return "<invalid value>"


def _change_text(
    label: str,
    old_present: bool,
    old_text: str,
    new_present: bool,
    new_text: str,
) -> str:
    if not old_present and not new_present:
        return ""
    if not old_present:
        return f"{label}: {new_text}"
    if not new_present:
        return f"{label} removed (was {old_text})"
    return f"{label} changed from {old_text} to {new_text}"


def _record(path: str, kind: str, text: str) -> dict[str, str]:
    return {"path": _printable(path), "kind": kind, "text": _printable(text)}


def _parse_reference(value: str) -> tuple[str, str] | None:
    raw = value.strip()
    scheme, separator, target = raw.partition(":")
    target = target.strip()
    if not separator:
        return None
    if scheme == "env" and _ENV_NAME_RE.fullmatch(target):
        return "env", target
    if scheme == "command" and target:
        return "command", target
    return None


def _reference_display(value: Any) -> tuple[str, bool]:
    """Return a safe display and whether it is a command reference."""
    if not isinstance(value, str):
        return "<invalid value>", False
    if not value.strip():
        return "(not set)", False
    parsed = _parse_reference(value)
    if parsed is None:
        return _KEY_WRITTEN, False
    scheme, target = parsed
    if scheme == "command":
        return f"command:{_printable(target)}", True
    return f"env:{_printable(target)}", False


def _api_key_source(value: str) -> tuple[str, tuple[str, str]]:
    if value.startswith("@keys/"):
        match = _KEY_FILE_REF_RE.fullmatch(value)
        if match:
            name = match.group(1)
            return f"encrypted key file {_printable(name)}", ("key_file", name)
        return "invalid key file reference", ("invalid_key_file", value)
    return _KEY_WRITTEN, ("literal", value)


def _key_source(entry: Any) -> tuple[str | None, str, bool, Any]:
    """Return field, safe text, command flag and raw-source identity."""
    if not isinstance(entry, Mapping):
        return None, "", False, None
    api_key = entry.get("api_key")
    if isinstance(api_key, str) and api_key:
        text, identity = _api_key_source(api_key)
        return "api_key", text, False, identity
    api_key_ref = entry.get("api_key_ref")
    if isinstance(api_key_ref, str) and api_key_ref:
        text, is_command = _reference_display(api_key_ref)
        parsed = _parse_reference(api_key_ref)
        identity = parsed if parsed is not None else ("invalid_reference", api_key_ref)
        return "api_key_ref", text, is_command, identity
    api_key_env = entry.get("api_key_env")
    if isinstance(api_key_env, str) and api_key_env:
        if _ENV_NAME_RE.fullmatch(api_key_env):
            return "api_key_env", f"env:{_printable(api_key_env)}", False, ("env", api_key_env)
        return (
            "api_key_env",
            "invalid environment variable name",
            False,
            ("invalid_env", api_key_env),
        )
    return None, "", False, None


def _routes_text(value: Any) -> str:
    if not _present(value):
        return "(none)"
    if not isinstance(value, list):
        return "<invalid model routes>"
    rendered: list[str] = []
    for rule in value:
        if not isinstance(rule, Mapping):
            rendered.append("<invalid route>")
            continue
        match = rule.get("match")
        route = rule.get("litellm_provider")
        match_text = _printable(match) if isinstance(match, str) and match else "(missing)"
        route_text = _printable(route) if isinstance(route, str) and route else "(missing)"
        rendered.append(f"{match_text} -> {route_text}")
    return "; ".join(rendered) if rendered else "(none)"


def _header_name(name: Any) -> str:
    return _printable(name) if isinstance(name, str) else "<invalid header name>"


def _header_names(value: Any) -> list[str] | None:
    if not isinstance(value, Mapping):
        return None
    return sorted({_header_name(name) for name in value})


def _header_names_text(value: Any) -> str:
    names = _header_names(value)
    if names is None:
        return "(not set)" if not _present(value) else "<invalid headers>"
    return ", ".join(names) if names else "(none)"


def _header_change_text(old_headers: Any, new_headers: Any) -> str:
    old_names = _header_names(old_headers)
    new_names = _header_names(new_headers)
    if old_names is not None and new_names is not None:
        if old_names != new_names:
            return _change_text(
                "header names",
                bool(old_names),
                ", ".join(old_names) if old_names else "(none)",
                bool(new_names),
                ", ".join(new_names) if new_names else "(none)",
            )
        return f"header values changed (header names: {', '.join(new_names) if new_names else '(none)'})"
    old_present = _present(old_headers)
    new_present = _present(new_headers)
    return _change_text(
        "header names",
        old_present,
        _header_names_text(old_headers),
        new_present,
        _header_names_text(new_headers),
    )


def _has_stored_key(entry: Any) -> bool:
    if not isinstance(entry, Mapping):
        return False
    api_key = entry.get("api_key")
    return isinstance(api_key, str) and bool(api_key)


def _accepts_stored_key(entry: Any) -> bool:
    """Whether a pulled provider may keep the locally stored key."""
    if not isinstance(entry, Mapping) or _present(entry.get("auth")):
        return False
    if _present(entry.get("api_key")):
        return False
    api_key_ref = entry.get("api_key_ref")
    if _present(api_key_ref):
        if not isinstance(api_key_ref, str):
            return False
        parsed = _parse_reference(api_key_ref)
        if parsed is None or parsed[0] != "env":
            return False
        return not os.environ.get(parsed[1])
    api_key_env = entry.get("api_key_env")
    if _present(api_key_env):
        if not isinstance(api_key_env, str) or not _ENV_NAME_RE.fullmatch(api_key_env):
            return False
        return not os.environ.get(api_key_env)
    return True


def _keep_stored_provider_keys(result: dict[str, Any], local: Mapping) -> None:
    pulled = result.get("providers")
    if not isinstance(pulled, dict):
        return
    local_providers = _section(local, "providers")
    for name, pulled_entry in list(pulled.items()):
        if not isinstance(pulled_entry, Mapping):
            continue
        local_entry = local_providers.get(name)
        if not isinstance(local_entry, Mapping) or not _has_stored_key(local_entry):
            continue
        pulled_base_url = _field(pulled_entry, "base_url", "")
        local_base_url = _field(local_entry, "base_url", "")
        if not isinstance(pulled_base_url, str) or not pulled_base_url:
            continue
        if not _same(pulled_base_url, local_base_url):
            continue
        if not _accepts_stored_key(pulled_entry):
            continue
        built = dict(pulled_entry)
        built["api_key"] = local_entry["api_key"]
        pulled[name] = built


def build_config(document: Any, current: Any) -> dict[str, Any]:
    """Return the pulled document with local cloud and integrations_file kept.

    A locally stored provider key is kept when the pulled provider has the same
    name and base_url, holds no key, and takes its key from an unset
    environment variable or no key source. A provider without a base_url does
    not qualify, since the key could go to a different server. Neither input is modified. A
    missing local setting is absent from the result even when the document
    supplies one.
    """
    source = dict(document) if isinstance(document, Mapping) else {}
    result = deepcopy(source)
    local = _mapping(current)
    for local_key in ("cloud", "integrations_file"):
        if local_key in local:
            result[local_key] = deepcopy(local[local_key])
        else:
            result.pop(local_key, None)
    _keep_stored_provider_keys(result, local)
    return result


def _add_source_change(
    records: list[dict[str, str]],
    shown_commands: set[str],
    base_path: str,
    old_entry: Any,
    new_entry: Any,
    category_kind: str,
) -> None:
    old_field, old_text, _, old_identity = _key_source(old_entry)
    new_field, new_text, new_command, new_identity = _key_source(new_entry)
    if _same(old_identity, new_identity):
        return
    field = new_field or old_field or "api_key"
    path = f"{base_path}.{field}"
    if not old_text:
        text = f"key source: {new_text}"
    elif not new_text:
        text = f"key source removed (was {old_text})"
    else:
        text = f"key source changed from {old_text} to {new_text}"
    records.append(_record(path, "command" if new_command else category_kind, text))
    if new_command:
        shown_commands.add(path)


def _add_inactive_command(
    records: list[dict[str, str]],
    shown_commands: set[str],
    path: str,
    old_entry: Any,
    new_entry: Any,
) -> None:
    if not isinstance(new_entry, Mapping):
        return
    new_ref = new_entry.get("api_key_ref")
    if not isinstance(new_ref, str):
        return
    parsed = _parse_reference(new_ref)
    if parsed is None or parsed[0] != "command":
        return
    old_ref = old_entry.get("api_key_ref") if isinstance(old_entry, Mapping) else None
    if isinstance(old_ref, str) and old_ref == new_ref:
        return
    if path in shown_commands:
        return
    command_text, _ = _reference_display(new_ref)
    if isinstance(old_ref, str) and old_ref.strip():
        old_text, _ = _reference_display(old_ref)
        text = f"command changed from {old_text} to {command_text}"
    else:
        text = command_text
    records.append(_record(path, "command", text))
    shown_commands.add(path)


def _provider_changes(
    records: list[dict[str, str]],
    shown_commands: set[str],
    name: Any,
    old_entry: Any,
    new_entry: Any,
) -> None:
    base_path = _path("providers", name)
    for field in _PROVIDER_SCALAR_FIELDS:
        old_value = _field(old_entry, field, "")
        new_value = _field(new_entry, field, "")
        if _same(old_value, new_value):
            continue
        is_address = field in _ADDRESS_FIELDS
        text = _change_text(
            field,
            _present(old_value),
            _scalar_text(old_value, address=is_address),
            _present(new_value),
            _scalar_text(new_value, address=is_address),
        )
        if text:
            records.append(_record(f"{base_path}.{field}", "provider", text))

    old_routes = _field(old_entry, "model_routes", [])
    new_routes = _field(new_entry, "model_routes", [])
    if not _same(old_routes, new_routes):
        text = _change_text(
            "model_routes",
            _present(old_routes),
            _routes_text(old_routes),
            _present(new_routes),
            _routes_text(new_routes),
        )
        if text:
            records.append(_record(f"{base_path}.model_routes", "provider", text))

    old_headers = _field(old_entry, "extra_headers", {})
    new_headers = _field(new_entry, "extra_headers", {})
    if not _same(old_headers, new_headers):
        text = _header_change_text(old_headers, new_headers)
        if text:
            records.append(_record(f"{base_path}.extra_headers", "provider", text))

    _add_source_change(records, shown_commands, base_path, old_entry, new_entry, "provider")
    _add_inactive_command(
        records,
        shown_commands,
        f"{base_path}.api_key_ref",
        old_entry,
        new_entry,
    )


def _credential_changes(
    records: list[dict[str, str]],
    shown_commands: set[str],
    name: Any,
    old_entry: Any,
    new_entry: Any,
) -> None:
    base_path = _path("credentials", name)
    _add_source_change(records, shown_commands, base_path, old_entry, new_entry, "credential")
    _add_inactive_command(
        records,
        shown_commands,
        f"{base_path}.api_key_ref",
        old_entry,
        new_entry,
    )


def _targets(config: Mapping) -> list[Any]:
    notifications = _section(config, "notifications")
    targets = notifications.get("targets")
    return targets if isinstance(targets, list) else []


def _notification_value(entry: Any, field: str) -> Any:
    if not isinstance(entry, Mapping):
        return None
    value = entry.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def _notification_changes(
    records: list[dict[str, str]],
    index: int,
    old_entry: Any,
    new_entry: Any,
) -> None:
    for field in ("url", "token"):
        old_value = _notification_value(old_entry, field)
        new_value = _notification_value(new_entry, field)
        if _same(old_value, new_value):
            continue
        old_present = old_value is not None
        new_present = new_value is not None
        old_text, _ = _reference_display(old_value) if old_present else ("", False)
        new_text, new_command = _reference_display(new_value) if new_present else ("", False)
        text = _change_text(field, old_present, old_text, new_present, new_text)
        if text:
            path = _path("notifications", "targets", index, field)
            records.append(_record(path, "command" if new_command else "notification", text))


def changes_to_confirm(new: Any, current: Any) -> list[dict[str, str]]:
    """Return new or changed settings that need the person's agreement.

    Each record has ``path``, ``kind`` and ``text``. Literal keys, literal
    notification URLs/tokens and header values are never included in a
    record; they are shown as ``a key written in the file`` or by header name.
    The list is ordered by section, then name, then field.
    """
    new_config = _mapping(new)
    current_config = _mapping(current)
    records: list[dict[str, str]] = []
    shown_commands: set[str] = set()

    old_providers = _section(current_config, "providers")
    new_providers = _section(new_config, "providers")
    provider_names = sorted(set(old_providers) | set(new_providers), key=str)
    for name in provider_names:
        if name in old_providers and name not in new_providers:
            records.append(_record(_path("providers", name), "provider", "provider removed"))
        _provider_changes(
            records,
            shown_commands,
            name,
            old_providers.get(name),
            new_providers.get(name),
        )

    old_credentials = _section(current_config, "credentials")
    new_credentials = _section(new_config, "credentials")
    credential_names = sorted(set(old_credentials) | set(new_credentials), key=str)
    for name in credential_names:
        if name in old_credentials and name not in new_credentials:
            records.append(
                _record(_path("credentials", name), "credential", "credential removed")
            )
        _credential_changes(
            records,
            shown_commands,
            name,
            old_credentials.get(name),
            new_credentials.get(name),
        )

    old_targets = _targets(current_config)
    new_targets = _targets(new_config)
    for index in range(max(len(old_targets), len(new_targets))):
        old_target = old_targets[index] if index < len(old_targets) else None
        new_target = new_targets[index] if index < len(new_targets) else None
        _notification_changes(records, index, old_target, new_target)

    return records


def _missing_from_key_entry(entry: Any, missing: set[str]) -> None:
    if not isinstance(entry, Mapping):
        return
    api_key = entry.get("api_key")
    if isinstance(api_key, str) and api_key.startswith("@keys/"):
        match = _KEY_FILE_REF_RE.fullmatch(api_key)
        if match:
            name = match.group(1)
            try:
                exists = provider_file(name).exists()
            except (OSError, ValueError):
                exists = True
            if not exists:
                missing.add(_printable(name))
    if _has_stored_key(entry):
        return

    api_key_env = entry.get("api_key_env")
    if isinstance(api_key_env, str) and _ENV_NAME_RE.fullmatch(api_key_env):
        if not os.environ.get(api_key_env):
            missing.add(_printable(api_key_env))

    api_key_ref = entry.get("api_key_ref")
    if isinstance(api_key_ref, str):
        parsed = _parse_reference(api_key_ref)
        if parsed is not None and parsed[0] == "env":
            variable = parsed[1]
            if not os.environ.get(variable):
                missing.add(_printable(variable))


def missing_keys(new: Any) -> list[str]:
    """Return names of missing encrypted key files and environment variables.

    ``command:`` references are never run and never checked. Names only are
    returned, sorted and de-duplicated.
    """
    if not isinstance(new, Mapping):
        return []
    missing: set[str] = set()
    for section_name in ("providers", "credentials"):
        section = _section(new, section_name)
        for entry in section.values():
            _missing_from_key_entry(entry, missing)

    for target in _targets(new):
        if not isinstance(target, Mapping):
            continue
        for field in ("url", "token"):
            value = target.get(field)
            if not isinstance(value, str):
                continue
            parsed = _parse_reference(value)
            if parsed is not None and parsed[0] == "env":
                variable = parsed[1]
                if not os.environ.get(variable):
                    missing.add(_printable(variable))

    return sorted(missing)


def dropped_names(new: Any, current: Any) -> dict[str, list[str]]:
    """Return provider and credential names present locally but absent from the pull.

    Names are printable, de-duplicated and sorted. No value, key or address is
    returned.
    """
    new_config = _mapping(new)
    current_config = _mapping(current)
    dropped: dict[str, list[str]] = {}
    for section_name in ("providers", "credentials"):
        old_section = _section(current_config, section_name)
        new_section = _section(new_config, section_name)
        names = [
            _printable(str(name))
            for name in sorted(set(old_section) - set(new_section), key=str)
        ]
        if names:
            dropped[section_name] = names
    return dropped


def unchecked_command_keys(new: Any) -> dict[str, list[str]]:
    """Return provider and credential names whose active key comes from a command.

    ``command:`` references are never run or checked. Only names are returned,
    sorted and de-duplicated; no command text is included.
    """
    if not isinstance(new, Mapping):
        return {}
    unchecked: dict[str, list[str]] = {}
    for section_name in ("providers", "credentials"):
        section = _section(new, section_name)
        names: list[str] = []
        for name in sorted(section, key=str):
            entry = section.get(name)
            if not isinstance(entry, Mapping):
                continue
            _field_name, _text, is_command, _identity = _key_source(entry)
            if is_command:
                names.append(_printable(str(name)))
        if names:
            unchecked[section_name] = names
    return unchecked
