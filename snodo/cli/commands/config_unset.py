"""Remove a setting or section from the user config file.

FILE: snodo/cli/commands/config_unset.py
"""

from __future__ import annotations

import copy
import sys
from typing import Any

import yaml

from snodo import config_store
from snodo.config_store import (
    CONFIG_BACKUP_ERROR,
    ConfigEtagMismatch,
    ConfigStoreError,
    backup_config,
    read_config_file,
    write_config,
)
from snodo.config_validation import validate_config_text


class ConfigUnsetError(ValueError):
    """A config setting cannot be removed safely from the file text."""


class ConfigKeyNotSet(Exception):
    """The requested dotted path is not present in the config file."""


_ORIGINAL_STORE_FUNCS = {
    "read_config_file": read_config_file,
    "backup_config": backup_config,
    "write_config": write_config,
}


def _store(name: str):
    """Resolve a config-store helper, honoring patches on either module."""
    local = globals()[name]
    if local is not _ORIGINAL_STORE_FUNCS[name]:
        return local
    return getattr(config_store, name)


def _split_comment(rest: str) -> tuple[str, str]:
    """Split a line suffix into its value part and optional comment."""
    quote, index = None, 0
    while index < len(rest):
        char = rest[index]
        if quote:
            if char == "\\" and quote == '"':
                index += 1
            elif char == quote:
                if quote == "'" and rest[index + 1:index + 2] == "'":
                    index += 1
                else:
                    quote = None
        elif char in "\"'":
            quote = char
        elif char == "#" and (index == 0 or rest[index - 1] in " \t"):
            start = index
            while start > 0 and rest[start - 1] in " \t":
                start -= 1
            return rest[:start], rest[start:]
        index += 1
    return rest, ""


def _load_mapping(text: str) -> dict[str, Any]:
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        raise ConfigUnsetError("Config YAML does not parse.") from None
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ConfigUnsetError("Config YAML must be a mapping.")
    return loaded


def _find_path(root: yaml.Node, key: str) -> list[tuple[yaml.Node, yaml.Node, yaml.Node]] | None:
    """Return (key node, value node, parent mapping) for each path segment."""
    parts = key.split(".")
    if any(not part for part in parts):
        return None
    node: yaml.Node = root
    chain: list[tuple[yaml.Node, yaml.Node, yaml.Node]] = []
    for part in parts:
        if not isinstance(node, yaml.MappingNode):
            return None
        match = None
        for key_node, value_node in node.value:
            if isinstance(key_node, yaml.ScalarNode) and str(key_node.value) == part:
                match = (key_node, value_node, node)
        if match is None:
            return None
        chain.append(match)
        node = match[1]
    return chain


def _empty_parent_replacement(line: str, key_node: yaml.ScalarNode) -> str:
    body = line.rstrip("\r\n")
    ending = line[len(body):]
    colon = body.find(":", key_node.end_mark.column)
    if colon < 0:
        raise ConfigUnsetError("This setting must be removed by hand.")
    value_part, comment = _split_comment(body[colon + 1:])
    if value_part.strip():
        raise ConfigUnsetError("This setting must be removed by hand.")
    return f"{body[:colon + 1]} {{}}{comment}{ending}"


def remove_key_from_text(text: str, key: str) -> tuple[str, list[dict[str, str]]]:
    """Return edited text with ``key`` removed and the remaining findings."""
    expected = copy.deepcopy(_load_mapping(text))
    try:
        root = yaml.compose(text)
    except yaml.YAMLError:
        raise ConfigUnsetError("Config YAML does not parse.") from None
    if root is None:
        raise ConfigKeyNotSet(key)
    chain = _find_path(root, key)
    if chain is None:
        raise ConfigKeyNotSet(key)
    if any(getattr(parent, "flow_style", False) for _, _, parent in chain):
        raise ConfigUnsetError(
            f"{key} is written inline; this setting must be removed by hand."
        )

    parts = key.split(".")
    cursor: Any = expected
    for part in parts[:-1]:
        cursor = cursor[part]
    cursor.pop(parts[-1], None)

    key_node, value_node, _ = chain[-1]
    start_line = key_node.start_mark.line
    end_line = max(value_node.end_mark.line, start_line + 1)
    key_column = key_node.start_mark.column

    lines = text.splitlines(keepends=True)
    delete: set[int] = set()
    for index in range(start_line, min(end_line, len(lines))):
        body = lines[index].rstrip("\r\n")
        stripped = body.lstrip()
        indent = len(body) - len(stripped)
        if not stripped:
            delete.add(index)
        elif stripped.startswith("#") and indent <= key_column:
            continue
        else:
            delete.add(index)

    replacements: dict[int, str] = {}
    ancestor: Any = expected
    for index, part in enumerate(parts[:-1]):
        ancestor = ancestor[part]
        if isinstance(ancestor, dict) and not ancestor:
            header_line = chain[index][0].start_mark.line
            replacements[header_line] = _empty_parent_replacement(
                lines[header_line], chain[index][0]
            )
        elif not isinstance(ancestor, dict):
            break

    result = "".join(
        replacements.get(index, line)
        for index, line in enumerate(lines)
        if index not in delete or index in replacements
    )

    if expected == {}:
        newline = "\r\n" if "\r\n" in text else "\n"
        final_newline = text.endswith(("\n", "\r"))
        remaining = [line for line in result.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        if not remaining:
            if result and not result.endswith(("\n", "\r")):
                result += newline
            result += "{}" + (newline if final_newline else "")

    try:
        parsed = yaml.safe_load(result)
        matches = yaml.safe_dump(parsed, sort_keys=True) == yaml.safe_dump(
            expected, sort_keys=True
        )
    except (TypeError, yaml.YAMLError):
        matches = False
    if not matches:
        raise ConfigUnsetError(
            f"{key} could not be removed automatically; this setting must be removed by hand."
        )

    old_findings = validate_config_text(text)
    new_findings = validate_config_text(result)
    if not old_findings and new_findings:
        details = "; ".join(
            f"{finding['path']}: {finding['message']}" for finding in new_findings
        )
        raise ConfigUnsetError(
            f"Removing {key} would make the configuration invalid: {details}"
        )
    return result, new_findings


def unset_config_key(key: str) -> int:
    """Remove one dotted setting or section from the user config file."""
    try:
        current = _store("read_config_file")()
    except ConfigStoreError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except OSError:
        print("Error: Config file could not be read.", file=sys.stderr)
        return 1

    try:
        updated, findings = remove_key_from_text(current.text, key)
    except ConfigKeyNotSet:
        print(f"Not set: {key}", file=sys.stderr)
        return 1
    except ConfigUnsetError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        backup_name = _store("backup_config")()
    except ConfigStoreError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception:
        print(f"Error: {CONFIG_BACKUP_ERROR}", file=sys.stderr)
        return 1
    if not backup_name:
        print(f"Error: {CONFIG_BACKUP_ERROR}", file=sys.stderr)
        return 1
    print(f"Backup: {backup_name}")

    try:
        _store("write_config")(current.etag, updated)
    except ConfigEtagMismatch as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except ConfigStoreError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except OSError:
        print("Error: Config file could not be saved.", file=sys.stderr)
        return 1

    print(f"Unset {key}")
    for finding in findings:
        print(
            f"{finding['path']} ({finding['section']}): "
            f"{finding['message']} Hint: {finding['hint']}"
        )
    return 0
