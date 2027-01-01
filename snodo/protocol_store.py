"""Read, preview, and atomically save a project's protocol file.

This module holds the protocol preview and write logic without any web imports
so both the web dashboard and the terminal dashboard can use it. HTTP request
parsing, security guards, and response mapping stay in the web layer.
"""

from __future__ import annotations

import difflib
import hashlib
import hmac
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from snodo.mcp.schema import build_protocol_schema_publication
from snodo.protocol_scalar_edit import ScalarEditError, apply_scalar_edits
from snodo.protocol_validation import validate_protocol


PROTOCOL_READ_ERROR = "Protocol file not found or could not be read."
PROTOCOL_ETAG_MISMATCH = "Protocol file changed on disk."
PROTOCOL_SAVE_ERROR = "Protocol file could not be saved."
PROTOCOL_INVALID_ERROR = "Edited protocol is invalid."
PROTOCOL_BACKUP_ERROR = "Protocol file could not be backed up."
PROTOCOL_BACKUP_NAME_ERROR = "Backup name is not a valid protocol backup name."
PROTOCOL_BACKUP_NOT_FOUND = "Protocol backup not found."
PROTOCOL_BACKUP_INVALID_ERROR = "Backup protocol is invalid."

BACKUP_PREFIX = "protocol.yml.bak-"
_BACKUP_NAME_RE = re.compile(r"protocol\.yml\.bak-\d{8}T\d{6}Z(?:-\d+)?")


class ProtocolStoreError(Exception):
    """Base exception for protocol store failures."""


class ProtocolReadError(ProtocolStoreError):
    """The project's protocol file could not be read or decoded."""


class ProtocolEtagMismatch(ProtocolStoreError):
    """The supplied etag does not match the protocol file on disk."""


class ProtocolWriteError(ProtocolStoreError):
    """The protocol file could not be replaced atomically."""


class ProtocolEditError(ValueError):
    """A protocol edit is invalid or cannot be verified."""


class ProtocolBackupError(ProtocolStoreError, ValueError):
    """A protocol backup operation failed."""


class ProtocolBackupNameError(ProtocolBackupError):
    """A backup name is not a plain backup name beside the protocol file."""


class ProtocolBackupNotFound(ProtocolBackupError):
    """The named protocol backup does not exist."""


class ProtocolBackupInvalid(ProtocolBackupError):
    """The named protocol backup does not validate as a protocol."""


@dataclass(frozen=True)
class ProtocolFile:
    """The current decoded protocol text and its content hash."""

    path: Path
    text: str
    etag: str


def _project_root(project: Any) -> Path:
    path = getattr(project, "path", project)
    return Path(path)


def protocol_path(project: Any) -> Path:
    """Return the protocol file path for a project object or root path."""
    return _project_root(project) / ".snodo" / "protocol.yml"


def _constant_time_text_equal(left: str, right: str) -> bool:
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def read_protocol(project: Any) -> ProtocolFile:
    """Read the project's protocol file together with its sha256 etag."""
    path = protocol_path(project)
    try:
        original_bytes = path.read_bytes()
        text = original_bytes.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise ProtocolReadError(PROTOCOL_READ_ERROR) from exc
    return ProtocolFile(path=path, text=text, etag=hashlib.sha256(original_bytes).hexdigest())


def preview_protocol(project: Any, etag: str, edits: list[dict[str, Any]]) -> dict[str, Any]:
    """Preview edits against the current etag without writing the file.

    Raises ProtocolReadError, ProtocolEtagMismatch, or ProtocolEditError. An
    edited protocol that fails validation is returned with ``valid`` False and
    its findings rather than raised.
    """
    current = read_protocol(project)
    if not _constant_time_text_equal(current.etag, etag):
        raise ProtocolEtagMismatch(PROTOCOL_ETAG_MISMATCH)
    try:
        updated, changes = apply_protocol_edits(current.text, edits)
    except ProtocolEditError:
        raise
    except (TypeError, ValueError) as exc:
        raise ProtocolEditError(str(exc)) from exc
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=current.path.parent, delete=True
    ) as temp:
        temp.write(updated)
        temp.flush()
        findings = validate_protocol(temp.name)
    publication = build_protocol_schema_publication()
    rules = [
        {"id": rule["id"], "description": rule["description"], "ok": True}
        for rule in publication["x-snodo-cross-field-rules"]
    ]
    diff = "".join(
        difflib.unified_diff(
            current.text.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=".snodo/protocol.yml",
            tofile=".snodo/protocol.yml",
        )
    )
    return {
        "diff": diff,
        "changes": changes,
        "valid": not findings,
        "rules": rules,
        "findings": findings,
        "text": updated,
    }


def _atomic_write(path: Path, text: str) -> None:
    fd, temp_path = tempfile.mkstemp(prefix=".protocol-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def write_protocol(project: Any, etag: str, text: str) -> None:
    """Atomically replace the protocol file after rechecking its etag."""
    path = protocol_path(project)
    try:
        # Recheck immediately before replacement to avoid overwriting intervening edits.
        current = path.read_bytes()
        if not _constant_time_text_equal(hashlib.sha256(current).hexdigest(), etag):
            raise ProtocolEtagMismatch(PROTOCOL_ETAG_MISMATCH)
        _atomic_write(path, text)
    except ProtocolEtagMismatch:
        raise
    except OSError as exc:
        raise ProtocolWriteError(PROTOCOL_SAVE_ERROR) from exc


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup_protocol(project: Any) -> str:
    """Copy the current protocol file to a new timestamped sibling backup."""
    path = protocol_path(project)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ProtocolReadError(PROTOCOL_READ_ERROR) from exc
    base = f"{path.name}.bak-{_utc_timestamp()}"
    name = base
    suffix = 1
    while True:
        try:
            fd = os.open(path.parent / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            name = f"{base}-{suffix}"
            suffix += 1
            continue
        except OSError as exc:
            raise ProtocolBackupError(PROTOCOL_BACKUP_ERROR) from exc
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            try:
                os.unlink(path.parent / name)
            except OSError:
                pass
            raise ProtocolBackupError(PROTOCOL_BACKUP_ERROR) from exc
        return name


def list_protocol_backups(project: Any) -> list[dict[str, Any]]:
    """Return protocol backups newest first with name, size and modified time."""
    folder = protocol_path(project).parent
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    found: list[tuple[int, str, dict[str, Any]]] = []
    for entry in entries:
        if not _BACKUP_NAME_RE.fullmatch(entry.name):
            continue
        try:
            if not entry.is_file():
                continue
            stat = entry.stat()
        except OSError:
            continue
        modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
        item = {"name": entry.name, "size": stat.st_size, "modified": modified}
        found.append((stat.st_mtime_ns, entry.name, item))
    found.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [item for _, _, item in found]


def restore_protocol(project: Any, name: str, etag: str) -> str:
    """Validate and restore a named backup, backing up the current file first."""
    path = protocol_path(project)
    folder = path.parent
    if (
        not isinstance(name, str)
        or not _BACKUP_NAME_RE.fullmatch(name)
        or Path(name).name != name
        or "/" in name
        or "\\" in name
        or ".." in name
    ):
        raise ProtocolBackupNameError(PROTOCOL_BACKUP_NAME_ERROR)
    try:
        folder_resolved = folder.resolve()
        backup_path = (folder / name).resolve()
    except OSError as exc:
        raise ProtocolBackupError(PROTOCOL_BACKUP_ERROR) from exc
    if backup_path.parent != folder_resolved:
        raise ProtocolBackupNameError(PROTOCOL_BACKUP_NAME_ERROR)
    if not backup_path.is_file():
        raise ProtocolBackupNotFound(PROTOCOL_BACKUP_NOT_FOUND)
    try:
        current = path.read_bytes()
    except OSError as exc:
        raise ProtocolReadError(PROTOCOL_READ_ERROR) from exc
    if not _constant_time_text_equal(hashlib.sha256(current).hexdigest(), etag):
        raise ProtocolEtagMismatch(PROTOCOL_ETAG_MISMATCH)
    try:
        restored_text = backup_path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise ProtocolBackupInvalid(PROTOCOL_BACKUP_INVALID_ERROR) from exc
    try:
        findings = validate_protocol(backup_path)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ProtocolBackupInvalid(PROTOCOL_BACKUP_INVALID_ERROR) from exc
    if findings:
        raise ProtocolBackupInvalid(PROTOCOL_BACKUP_INVALID_ERROR)
    replaced_backup = backup_protocol(project)
    try:
        current_again = path.read_bytes()
        if not _constant_time_text_equal(hashlib.sha256(current_again).hexdigest(), etag):
            raise ProtocolEtagMismatch(PROTOCOL_ETAG_MISMATCH)
        _atomic_write(path, restored_text)
    except ProtocolEtagMismatch:
        raise
    except OSError as exc:
        raise ProtocolWriteError(PROTOCOL_SAVE_ERROR) from exc
    return replaced_backup


restore_protocol_backup = restore_protocol


def _quoted(value: str) -> str:
    """Encode a string as a YAML double-quoted scalar."""
    return yaml.safe_dump(value, allow_unicode=True, default_style='"',
                          default_flow_style=True, width=10**9).strip()


def _lines(text: str) -> tuple[list[str], str]:
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.splitlines(keepends=True), newline


def _span(lines: list[str], key: str, identity_key: str, identity: str) -> tuple[int, int]:
    root = re.compile(rf"^  - {re.escape(identity_key)}:\s*['\"]?([^'\"\s]+)")
    starts = [i for i, line in enumerate(lines) if root.match(line.rstrip("\r\n"))]
    for pos, start in enumerate(starts):
        if root.match(lines[start].rstrip("\r\n")).group(1) != identity:
            continue
        end = starts[pos + 1] if pos + 1 < len(starts) else len(lines)
        # The next root list item or top-level key ends this block.
        for i in range(start + 1, end):
            if lines[i].startswith(("  - ", "modes:", "validators:", "disagreement_policy:", "initial_mode:")):
                end = i
                break
        return start, end
    raise ProtocolEditError(f"unknown {identity_key.removesuffix('_id')} id {identity!r} (field {key})")


def _edit_field(lines: list[str], start: int, end: int, field: str, value: Any, newline: str) -> None:
    key_line = re.compile(rf"^    {re.escape(field)}:")
    found = next((i for i in range(start + 1, end) if key_line.match(lines[i])), None)
    if field == "max_tool_turns":
        if found is not None:
            comment = re.search(r"\s+(#.*?)(?:\r?\n)?$", lines[found])
            suffix = f"  {comment.group(1)}" if comment else ""
            if value is None:
                lines[found:found + 1] = [f"    {comment.group(1)}{newline}"] if comment else []
            else:
                lines[found] = f"    {field}: {value}{suffix}{newline}"
        elif value is not None:
            if not lines[start].endswith(("\n", "\r")):
                lines[start] += newline
                lines.insert(start + 1, f"    {field}: {value}")
            else:
                lines.insert(start + 1, f"    {field}: {value}{newline}")
        return
    if found is not None:
        finish = found + 1
        while finish < end and lines[finish].startswith("      "):
            finish += 1
        # Empty tools and cleared caps are represented by an absent key.
        if (field == "tools" and value == []) or (field == "severity_cap" and value is None):
            lines[found:finish] = []
            return
        # Preserve comments and unrelated lines within a criteria sequence using item matching.
        if field == "criteria" and isinstance(value, list):
            item_re = re.compile(r"^      - (.*?)(?:\r?\n)?$")
            original_lines = lines[found + 1:finish]
            items: list[tuple[str, list[str], str]] = []
            comments: list[str] = []
            for line in original_lines:
                match = item_re.match(line)
                if match:
                    try:
                        parsed_item = yaml.safe_load(match.group(1))
                    except yaml.YAMLError:
                        parsed_item = None
                    items.append((str(parsed_item), comments, line))
                    comments = []
                elif line.lstrip().startswith("#"):
                    comments.append(line)
            matcher = difflib.SequenceMatcher(a=[item for item, _, _ in items], b=value, autojunk=False)
            output: list[str] = []
            for tag, a1, a2, b1, b2 in matcher.get_opcodes():
                if tag == "equal":
                    output.extend(comment for _, attached, _ in items[a1:a2] for comment in attached)
                    output.extend(line for _, _, line in items[a1:a2])
                elif tag in {"replace", "insert"}:
                    output.extend(f"      - {_quoted(str(item))}{newline}" for item in value[b1:b2])
            # Keep comment-only content when the list is emptied, then emit [] inline.
            if not value:
                comments_only = [line for line in original_lines if line.lstrip().startswith("#")]
                lines[found:finish] = [f"    {field}: []{newline}"] + comments_only
            else:
                lines[found + 1:finish] = output
            return
        if isinstance(value, list):
            if not value:
                replacement = [f"    {field}: []{newline}"]
            else:
                replacement = [f"    {field}:{newline}"] + [f"      - {_quoted(str(item))}{newline}" for item in value]
        elif value is None:
            replacement = [f"    {field}: null{newline}"]
        elif isinstance(value, bool):
            replacement = [f"    {field}: {str(value).lower()}{newline}"]
        else:
            replacement = [f"    {field}: {_quoted(str(value))}{newline}"]
        lines[found:finish] = replacement
    else:
        # Insert before the first existing field at/after the canonical location.
        order = ["validator_type", "evaluation_phase", "severity_cap", "tools", "criteria"]
        rank = order.index(field) if field in order else len(order)
        insert = end
        for i in range(start + 1, end):
            match = re.match(r"^    ([a-z_]+):", lines[i])
            if match and match.group(1) in order and order.index(match.group(1)) > rank:
                insert = i
                break
        if isinstance(value, list):
            replacement = [f"    {field}: []{newline}"] if not value else [f"    {field}:{newline}"] + [f"      - {_quoted(str(x))}{newline}" for x in value]
        elif value is None:
            replacement = [f"    {field}: null{newline}"]
        else:
            replacement = [f"    {field}: {_quoted(str(value))}{newline}"]
        lines[insert:insert] = replacement


def apply_protocol_edits(text: str, edits: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Apply validator/mode and scalar edits, returning updated YAML and changes.

    Validator edits use ``validator_id`` plus any of ``type``, ``phase``,
    ``severity_cap``, ``tools``, ``criteria`` or ``max_tool_turns``. Mode edits use ``mode_id``
    and either ``add_validator`` or ``remove_validator``. Scalar edits use
    ``section``, ``field`` and ``value`` and are bounded by the scalar helper.
    """
    if not edits:
        return text, []
    scalar_edits: list[dict[str, Any]] = []
    structural_edits: list[dict[str, Any]] = []
    for edit in edits:
        if isinstance(edit, Mapping) and "section" in edit:
            if "validator_id" in edit or "mode_id" in edit:
                raise ProtocolEditError("each edit must not mix section with validator_id or mode_id")
            scalar_edits.append(edit)
        else:
            structural_edits.append(edit)
    try:
        original = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ProtocolEditError(f"protocol YAML does not parse: {exc}") from exc
    if not isinstance(original, dict):
        raise ProtocolEditError("protocol YAML must be a mapping")
    lines, newline = _lines(text)
    changes: list[dict[str, Any]] = []
    mapping = {"type": "validator_type", "phase": "evaluation_phase", "severity_cap": "severity_cap", "tools": "tools", "criteria": "criteria", "max_tool_turns": "max_tool_turns"}
    for edit in structural_edits:
        if "validator_id" in edit:
            vid = str(edit["validator_id"])
            unsupported = set(edit) - ({"validator_id"} | set(mapping))
            if unsupported:
                key = sorted(unsupported)[0]
                supported = ", ".join(["validator_id", *mapping])
                raise ProtocolEditError(f"validator {vid!r}: unsupported key {key!r}; supported keys: {supported}")
            validator = next((v for v in original.get("validators", []) if v.get("validator_id") == vid), None)
            if validator is None:
                raise ProtocolEditError(f"unknown validator id {vid!r}")
            start, end = _span(lines, "validator", "validator_id", vid)
            for input_key, field in mapping.items():
                if input_key not in edit:
                    continue
                value = edit[input_key]
                if input_key == "max_tool_turns":
                    if value is None or value == "":
                        value = None
                    elif type(value) is not int or not 1 <= value <= 200:
                        raise ProtocolEditError(f"validator {vid!r} field max_tool_turns must be an integer from 1 to 200")
                if input_key == "phase" and value not in {"pre_execute", "post_execute"}:
                    raise ProtocolEditError(f"validator {vid!r} field {field}: invalid phase")
                before = validator.get(field)
                _edit_field(lines, start, end, field, value, newline)
                changes.append({"validator": vid, "field": field, "before": before, "after": value})
                # Recompute span after potential size change.
                start, end = _span(lines, "validator", "validator_id", vid)
        elif "mode_id" in edit:
            mid = str(edit["mode_id"])
            mode = next((m for m in original.get("modes", []) if m.get("mode_id") == mid), None)
            if mode is None:
                raise ProtocolEditError(f"unknown mode id {mid!r}")
            action = "add_validator" if "add_validator" in edit else "remove_validator"
            vid = str(edit.get(action))
            if not any(v.get("validator_id") == vid for v in original.get("validators", [])):
                raise ProtocolEditError(f"mode {mid!r} field validators: unknown validator id {vid!r}")
            before = list(mode.get("validators") or [])
            after = before.copy()
            if action == "add_validator" and vid not in after:
                after.append(vid)
            if action == "remove_validator":
                after = [item for item in after if item != vid]
            block = next((i for i, line in enumerate(lines) if re.match(rf'^  - mode_id: ["\']?{re.escape(mid)}(?:["\']?)$', line.rstrip("\r\n"))), None)
            if block is None:
                raise ProtocolEditError(f"unknown mode id {mid!r}")
            finish = next((i for i in range(block + 1, len(lines)) if lines[i].startswith("  - mode_id:")), len(lines))
            key = next((i for i in range(block + 1, finish) if re.match(r"^    validators:", lines[i])), None)
            if key is None:
                raise ProtocolEditError(f"mode {mid!r} field validators is missing")
            end = key + 1
            while end < finish and lines[end].startswith("      "):
                end += 1
            repl = [f"    validators: []{newline}"] if not after else [f"    validators:{newline}"] + [f"      - {_quoted(item)}{newline}" for item in after]
            lines[key:end] = repl
            changes.append({"validator": vid, "field": f"mode:{mid}.validators", "before": before, "after": after})
        else:
            raise ProtocolEditError("each edit must name validator_id or mode_id")
    result = "".join(lines)
    try:
        parsed = yaml.safe_load(result)
    except yaml.YAMLError as exc:
        last = changes[-1]
        raise ProtocolEditError(f"validator {last['validator']!r} field {last['field']}: result does not parse: {exc}") from exc
    for change in changes:
        if change["field"].startswith("mode:"):
            mid = change["field"].split(":", 1)[1].split(".", 1)[0]
            target = next(m for m in parsed["modes"] if m["mode_id"] == mid)
            actual = target.get("validators") or []
        else:
            target = next(v for v in parsed["validators"] if v["validator_id"] == change["validator"])
            actual = target.get(change["field"])
            if change["field"] == "tools" and change["after"] == [] and actual is None:
                actual = []
        if actual != change["after"]:
            raise ProtocolEditError(f"validator {change['validator']!r} field {change['field']}: requested change is not visible")
    if scalar_edits:
        try:
            result, scalar_changes = apply_scalar_edits(result, scalar_edits)
        except ScalarEditError as exc:
            raise ProtocolEditError(str(exc)) from exc
        changes.extend(scalar_changes)
    return result, changes
