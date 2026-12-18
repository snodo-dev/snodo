"""Comment-preserving edits for bounded protocol execution and queue scalars."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from typing import Any

import yaml
from pydantic import ValidationError

from snodo.compiler.models import ExecutionConfig, QueueConfig


class ScalarEditError(ValueError):
    """A scalar protocol edit is refused."""


SCALAR_FIELDS: dict[str, frozenset[str]] = {
    "execution": frozenset("max_retries branch_ttl_days max_recovery_depth max_total_fix_attempts branch_prefix base_branch".split()),
    "queue": frozenset("parallel_runs non_blocking".split()),
}
_INT_FIELDS = frozenset("max_retries branch_ttl_days max_recovery_depth max_total_fix_attempts parallel_runs".split())
_PREFIX_RE = re.compile(r"[A-Za-z0-9._/-]+")
_SECTION_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):(.*)$")
_KEY_RE = re.compile(r"^  ([A-Za-z_][A-Za-z0-9_]*):(.*)$")

def _validate(section: str, field: str, value: Any) -> None:
    if value is None:
        return
    if field in _INT_FIELDS and (isinstance(value, bool) or not isinstance(value, int)):
        raise ScalarEditError(f"{field} must be an integer")
    if field == "non_blocking" and not isinstance(value, bool):
        raise ScalarEditError("non_blocking must be a boolean")
    if field == "branch_prefix":
        if not isinstance(value, str) or not _PREFIX_RE.fullmatch(value) or value.startswith("-") or ".." in value:
            raise ScalarEditError("branch_prefix is not a valid branch prefix")
        return
    if field == "base_branch" and not isinstance(value, str):
        raise ScalarEditError("base_branch must be a string")
    model = ExecutionConfig if section == "execution" else QueueConfig
    try:
        model(**{field: value})
    except ValidationError as exc:
        raise ScalarEditError(f"{field}: {exc.errors()[0]['msg']}") from exc

def _parse_edit(edit: Any) -> tuple[str, str, Any]:
    if not isinstance(edit, Mapping):
        raise ScalarEditError("each edit must be a mapping")
    extra = set(edit) - {"section", "field", "value"}
    if extra:
        raise ScalarEditError(f"unknown edit key {next(iter(extra))!r}")
    if not {"section", "field", "value"} <= set(edit):
        raise ScalarEditError("each edit needs section, field and value")
    section, field, value = edit["section"], edit["field"], edit["value"]
    if not isinstance(section, str) or section not in SCALAR_FIELDS:
        raise ScalarEditError(f"section {section!r} is not editable")
    if not isinstance(field, str) or field not in SCALAR_FIELDS[section]:
        raise ScalarEditError(f"field {field!r} is not editable in section {section!r}")
    _validate(section, field, value)
    return section, field, value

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

def _encode(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return yaml.safe_dump(value, allow_unicode=True, default_style='"', default_flow_style=True, width=10**9).strip()

def _section_span(lines: list[str], section: str) -> tuple[int, int] | None:
    for index, line in enumerate(lines):
        match = _SECTION_RE.match(line.rstrip("\r\n"))
        if not match or match.group(1) != section:
            continue
        value_part, _ = _split_comment(match.group(2))
        if value_part.strip():
            raise ScalarEditError(f"{section} section is written in flow style; only block mappings can be edited")
        end = next((o for o in range(index + 1, len(lines)) if lines[o].strip() and not lines[o][0].isspace() and not lines[o].lstrip().startswith("#")), len(lines))
        return index, end
    return None

def _find_key(lines: list[str], start: int, end: int, field: str) -> int | None:
    target = None
    for index in range(start + 1, end):
        match = _KEY_RE.match(lines[index].rstrip("\r\n"))
        if not match:
            continue
        value_part, _ = _split_comment(match.group(2))
        tail = next((line for line in lines[index + 1:end] if line.strip() and not line.lstrip().startswith("#")), None)
        if value_part.strip().startswith(("|", ">")) or (tail is not None and not _KEY_RE.match(tail.rstrip("\r\n"))):
            raise ScalarEditError(f"{match.group(1)} spans several lines; only single-line scalars can be edited")
        if match.group(1) == field:
            target = index
    return target

def _insert_key_line(lines: list[str], start: int, end: int, field: str, value: Any,
                     newline: str, final_newline: bool) -> None:
    keys = [i for i in range(start + 1, end) if _KEY_RE.match(lines[i].rstrip("\r\n"))]
    insert_at = (keys[-1] + 1) if keys else start + 1
    text = f"  {field}: {_encode(value)}"
    if insert_at < len(lines):
        lines.insert(insert_at, text + newline)
        return
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    lines.append(text + (newline if final_newline else ""))

def _replace_key_line(line: str, field: str, value: Any) -> str:
    body = line.rstrip("\r\n")
    _, comment = _split_comment(body[len(f"  {field}:"):])
    return f"  {field}: {_encode(value)}{comment}{line[len(body):]}"

def _append_section(lines: list[str], section: str, field: str, value: Any,
                    newline: str, final_newline: bool) -> None:
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    if lines and lines[-1].strip():
        lines.append(newline)
    lines.extend([f"{section}:{newline}", f"  {field}: {_encode(value)}" + (newline if final_newline else "")])

def apply_scalar_edits(text: str, edits: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Apply bounded execution/queue scalar edits, keeping comments and layout."""
    if not edits:
        return text, []
    try:
        original = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ScalarEditError(f"protocol YAML does not parse: {exc}") from exc
    if not isinstance(original, dict):
        raise ScalarEditError("protocol YAML must be a mapping")
    expected = copy.deepcopy(original)
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    final_newline = text.endswith(("\n", "\r"))
    changes: list[dict[str, Any]] = []
    for edit in edits:
        section, field, value = _parse_edit(edit)
        span = _section_span(lines, section)
        if span is None:
            start = end = key_index = None
        else:
            start, end = span
            key_index = _find_key(lines, start, end, field)
        current = expected.get(section)
        if current is not None and not isinstance(current, dict):
            raise ScalarEditError(f"{section} must be a mapping")
        if span is not None and key_index is None and isinstance(current, dict) and field in current:
            raise ScalarEditError(f"{section}.{field} is not a single-line key")
        before = current.get(field) if isinstance(current, dict) else None
        if value is None:
            if key_index is not None:
                del lines[key_index]
                if current is not None:
                    current.pop(field, None)
                    expected[section] = current or None
                changes.append({"section": section, "field": field, "before": before, "after": None})
            continue
        if span is None:
            _append_section(lines, section, field, value, newline, final_newline)
            expected[section] = {field: value}
        else:
            if key_index is not None:
                lines[key_index] = _replace_key_line(lines[key_index], field, value)
            else:
                _insert_key_line(lines, start, end, field, value, newline, final_newline)
            target = current if isinstance(current, dict) else {}
            target[field] = value
            expected[section] = target
        changes.append({"section": section, "field": field, "before": before, "after": value})
    result = "".join(lines)
    if not final_newline and result.endswith(newline):
        result = result[:-len(newline)]
    try:
        parsed = yaml.safe_load(result)
    except yaml.YAMLError as exc:
        raise ScalarEditError(f"edited protocol YAML does not parse: {exc}") from exc
    if yaml.safe_dump(parsed, sort_keys=True) != yaml.safe_dump(expected, sort_keys=True):
        raise ScalarEditError("edited protocol does not show exactly the requested changes")
    return result, changes
