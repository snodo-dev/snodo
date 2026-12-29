"""Comment-preserving edits for allowlisted user-config scalars."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from typing import Any

import yaml


class ConfigScalarEditError(ValueError):
    """A user-config scalar edit is refused."""


# Dotted path -> (minimum, maximum or None). The allowlist is closed here.
SCALAR_FIELDS: dict[str, tuple[int, int | None]] = {
    "llm.coder.max_tool_turns": (1, 200),
    "llm.coder.timeout_seconds": (1, None),
    "llm.coder.silence_timeout_seconds": (1, None),
    "llm.validator.max_tool_turns": (1, 200),
}
ALLOWED_PATHS = frozenset(SCALAR_FIELDS)
_SECTION_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):(.*)$")
_ROLE_RE = re.compile(r"^  ([A-Za-z_][A-Za-z0-9_]*):(.*)$")
_KEY_RE = re.compile(r"^    ([A-Za-z_][A-Za-z0-9_]*):(.*)$")

def _validate_value(path: str, value: Any, rule: tuple[int, int | None]) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigScalarEditError(f"{path} must be an integer")
    minimum, maximum = rule
    if maximum is None and value < minimum:
        raise ConfigScalarEditError(f"{path} must be at least {minimum}")
    if maximum is not None and (value < minimum or value > maximum):
        raise ConfigScalarEditError(f"{path} must be between {minimum} and {maximum}")

def _parse_edit(edit: Any) -> tuple[str, str, str, str, int]:
    if not isinstance(edit, Mapping):
        raise ConfigScalarEditError("each edit must be a mapping")
    keys = set(edit)
    if keys - {"path", "value"}:
        raise ConfigScalarEditError("each edit accepts only path and value")
    if not {"path", "value"} <= keys:
        raise ConfigScalarEditError("each edit needs path and value")
    path = edit["path"]
    if not isinstance(path, str) or path not in SCALAR_FIELDS:
        raise ConfigScalarEditError("config path is not editable")
    value = edit["value"]
    _validate_value(path, value, SCALAR_FIELDS[path])
    section, role, field = path.split(".")
    return path, section, role, field, value

def _split_comment(rest: str) -> tuple[str, str]:
    """Split a line suffix into its value and optional inline comment suffix."""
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

def _has_content(text: str) -> bool:
    return any(line.strip() and not line.lstrip().startswith("#") for line in text.splitlines())

def _flow_or_map_error(target: str, value_part: str) -> None:
    if value_part.strip().startswith(("{", "[")):
        raise ConfigScalarEditError(f"{target} is written in flow style; only block mappings can be edited")
    raise ConfigScalarEditError(f"{target} must be a mapping")

def _section_span(lines: list[str], section: str) -> tuple[int, int] | None:
    for index, line in enumerate(lines):
        match = _SECTION_RE.match(line.rstrip("\r\n"))
        if not match or match.group(1) != section:
            continue
        value_part, _ = _split_comment(match.group(2))
        if value_part.strip():
            _flow_or_map_error(f"{section} section", value_part)
        end = next((o for o in range(index + 1, len(lines)) if lines[o].strip()
                    and not lines[o].lstrip().startswith("#") and not lines[o][0].isspace()), len(lines))
        return index, end
    return None

def _role_span(lines: list[str], start: int, end: int, role: str) -> tuple[int, int] | None:
    for index in range(start + 1, end):
        match = _ROLE_RE.match(lines[index].rstrip("\r\n"))
        if not match or match.group(1) != role:
            continue
        value_part, _ = _split_comment(match.group(2))
        if value_part.strip():
            _flow_or_map_error(f"llm.{role} mapping", value_part)
        role_end = next((o for o in range(index + 1, end) if lines[o].strip()
                         and not lines[o].lstrip().startswith("#")
                         and len(lines[o]) - len(lines[o].lstrip(" ")) <= 2), end)
        return index, role_end
    return None

def _find_key(lines: list[str], start: int, end: int, role_path: str, field: str) -> int | None:
    target = None
    for index in range(start + 1, end):
        match = _KEY_RE.match(lines[index].rstrip("\r\n"))
        if not match:
            continue
        value_part, _ = _split_comment(match.group(2))
        tail = next((line for line in lines[index + 1:end]
                     if line.strip() and not line.lstrip().startswith("#")), None)
        if value_part.strip().startswith(("|", ">")) or (
            tail is not None and not _KEY_RE.match(tail.rstrip("\r\n"))
        ):
            raise ConfigScalarEditError(f"{role_path} has a key that spans several lines; only single-line scalars can be edited")
        if match.group(1) == field:
            target = index
    return target

def _insert_lines(lines: list[str], index: int, block: list[str], newline: str, final_newline: bool) -> None:
    if index >= len(lines):
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        for position, text in enumerate(block):
            suffix = newline if (position < len(block) - 1 or final_newline) else ""
            lines.append(text + suffix)
    else:
        for position, text in enumerate(block):
            lines.insert(index + position, text + newline)

def _append_section(lines: list[str], section: str, role: str, field: str, value: int,
                    newline: str, final_newline: bool) -> None:
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    if lines and lines[-1].strip():
        lines.append(newline)
    _insert_lines(lines, len(lines), [f"{section}:", f"  {role}:", f"    {field}: {value}"], newline, final_newline)

def _insert_role(lines: list[str], start: int, end: int, role: str, field: str, value: int,
                 newline: str, final_newline: bool) -> None:
    content = [i for i in range(start + 1, end)
               if lines[i].strip() and not lines[i].lstrip().startswith("#")]
    index = content[-1] + 1 if content else start + 1
    _insert_lines(lines, index, [f"  {role}:", f"    {field}: {value}"], newline, final_newline)

def _insert_key(lines: list[str], start: int, end: int, field: str, value: int,
                newline: str, final_newline: bool) -> None:
    keys = [i for i in range(start + 1, end) if _KEY_RE.match(lines[i].rstrip("\r\n"))]
    index = keys[-1] + 1 if keys else start + 1
    _insert_lines(lines, index, [f"    {field}: {value}"], newline, final_newline)

def _replace_key_line(line: str, field: str, value: int) -> str:
    body = line.rstrip("\r\n")
    _, comment = _split_comment(body[len(f"    {field}:"):])
    return f"    {field}: {value}{comment}{line[len(body):]}"

def _render_flow_scalar(value: Any) -> str:
    dumped = yaml.safe_dump(value, default_flow_style=True, sort_keys=False, width=10**9)
    lines = dumped.splitlines()
    if lines and lines[-1] == "...":
        lines = lines[:-1]
    return "\n".join(lines)


def _render_flow_entry(path: tuple[str, ...], value: Any) -> str:
    addition: Any = value
    for component in reversed(path):
        addition = {component: addition}
    dumped = yaml.safe_dump(
        addition, default_flow_style=True, sort_keys=False, width=10**9
    ).strip()
    if dumped.startswith("{") and dumped.endswith("}"):
        dumped = dumped[1:-1].strip()
    return dumped


def _insert_into_flow_mapping(text: str, node: yaml.MappingNode, entry: str) -> str:
    open_index = node.start_mark.index
    close_index = node.end_mark.index - 1
    inner = text[open_index + 1:close_index]
    if not inner.strip():
        replacement = entry
    else:
        content = inner.rstrip()
        trailing = inner[len(content):]
        if content.endswith(","):
            replacement = content + " " + entry + trailing
        else:
            replacement = content + ", " + entry + trailing
    return text[:open_index + 1] + replacement + text[close_index:]


def _try_flow_scalar_edit(text: str, path: tuple[str, ...], value: int) -> str | None:
    """Edit a scalar whose parent mapping is written in flow style."""
    if not text.strip():
        return None
    try:
        root = yaml.compose(text)
    except yaml.YAMLError:
        return None
    node = root
    chain: list[tuple[yaml.MappingNode, yaml.Node, yaml.Node]] = []
    for depth, key in enumerate(path):
        if not isinstance(node, yaml.MappingNode):
            return None
        match = None
        for key_node, value_node in node.value:
            if isinstance(key_node, yaml.ScalarNode) and str(key_node.value) == key:
                match = (key_node, value_node)
        if match is None:
            if not node.flow_style:
                return None
            entry = _render_flow_entry(path[depth:], value)
            return _insert_into_flow_mapping(text, node, entry)
        chain.append((node, match[0], match[1]))
        node = match[1]
    parent, _key_node, value_node = chain[-1]
    if not parent.flow_style:
        return None
    return (
        text[:value_node.start_mark.index]
        + _render_flow_scalar(value)
        + text[value_node.end_mark.index:]
    )


def apply_config_scalar_edits(text: str, edits: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Apply bounded user-config scalar edits, keeping comments and layout."""
    if not edits:
        return text, []
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError:
        raise ConfigScalarEditError("config YAML does not parse") from None
    original = {} if loaded is None and not _has_content(text) else loaded
    if not isinstance(original, dict):
        raise ConfigScalarEditError("config YAML must be a mapping")
    expected = copy.deepcopy(original)
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    final_newline = text.endswith(("\n", "\r"))
    changes: list[dict[str, Any]] = []
    applied_paths: list[str] = []
    for edit in edits:
        path, section, role, field, value = _parse_edit(edit)
        applied_paths.append(path)
        llm_current = expected.get(section)
        role_current = llm_current.get(role) if isinstance(llm_current, dict) else None
        before = role_current.get(field) if isinstance(role_current, dict) else None
        flow_updated = _try_flow_scalar_edit(
            "".join(lines), (section, role, field), value
        )
        if flow_updated is not None:
            if llm_current is not None and not isinstance(llm_current, dict):
                raise ConfigScalarEditError(f"{section} must be a mapping")
            if role_current is not None and not isinstance(role_current, dict):
                raise ConfigScalarEditError(f"{section}.{role} must be a mapping")
            lines = flow_updated.splitlines(keepends=True)
            target = role_current if isinstance(role_current, dict) else {}
            target[field] = value
            if isinstance(llm_current, dict):
                llm_current[role] = target
            else:
                expected[section] = {role: target}
            changes.append({"path": path, "before": before, "after": value})
            continue
        span = _section_span(lines, section)
        role_span = None
        key_index = None
        if span is None:
            if section in original:
                raise ConfigScalarEditError(f"{section} is not a single-line block mapping")
        else:
            start, end = span
            role_span = _role_span(lines, start, end, role)
            if role_span is not None:
                role_start, role_end = role_span
        if llm_current is not None and not isinstance(llm_current, dict):
            raise ConfigScalarEditError(f"{section} must be a mapping")
        if role_current is not None and not isinstance(role_current, dict):
            raise ConfigScalarEditError(f"{section}.{role} must be a mapping")
        if span is not None and role_span is None and isinstance(llm_current, dict) and role in llm_current:
            raise ConfigScalarEditError(f"{section}.{role}.{field} is not a single-line block mapping")
        if role_span is not None:
            key_index = _find_key(lines, role_start, role_end, f"{section}.{role}", field)
            if key_index is None and isinstance(role_current, dict) and field in role_current:
                raise ConfigScalarEditError(f"{path} is not a single-line key")
        if span is None:
            _append_section(lines, section, role, field, value, newline, final_newline)
            expected[section] = {role: {field: value}}
        elif role_span is None:
            _insert_role(lines, start, end, role, field, value, newline, final_newline)
            if isinstance(llm_current, dict):
                llm_current[role] = {field: value}
            else:
                expected[section] = {role: {field: value}}
        else:
            if key_index is not None:
                lines[key_index] = _replace_key_line(lines[key_index], field, value)
            else:
                _insert_key(lines, role_start, role_end, field, value, newline, final_newline)
            target = role_current if isinstance(role_current, dict) else {}
            target[field] = value
            if isinstance(llm_current, dict):
                llm_current[role] = target
            else:
                expected[section] = {role: target}
        changes.append({"path": path, "before": before, "after": value})
    result = "".join(lines)
    if not final_newline and result.endswith(newline):
        result = result[:-len(newline)]
    settings = ", ".join(applied_paths)
    try:
        parsed = yaml.safe_load(result)
    except Exception:
        raise ConfigScalarEditError(
            f"edited config YAML does not parse for {settings}"
        ) from None
    try:
        matches = yaml.safe_dump(parsed, sort_keys=True) == yaml.safe_dump(
            expected, sort_keys=True
        )
    except Exception:
        matches = False
    if not matches:
        raise ConfigScalarEditError(
            f"edited config does not show exactly the requested changes for {settings}"
        )
    return result, changes
