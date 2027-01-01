"""Link a protocol to the collected decision rules and remove copied rules.

FILE: snodo/cli/commands/adr_link.py

``snodo adr link`` first collects the rules of the decision records, as
``snodo adr rules`` does, and stops without changing anything when a record in
force has no ``## Rules`` section.  It then prepares the protocol change:
adds the top-level ``decision_rules`` path, removes validator criteria whose
citation names a record of the decisions folder, keeps every other criterion
and every comment, gives a check that judged decisions only with copies the
folder as its ``decision_shortlist_path``, and keeps at least one criterion on
any validator whose copies are all removed.

The diff is shown and the person is asked once, with No as the default.  Only
after a yes is the protocol backed up and written.  ``--yes`` is the explicit
form for scripts; without a terminal and without ``--yes`` the diff is shown
and nothing is written.  The changed protocol is validated before the backup
or write, so a protocol that would not load is never written.  No MCP tool is
registered for this command (ADR 026).
"""

from __future__ import annotations

import contextlib
import difflib
import io
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, List, Optional

import yaml

from snodo import protocol_store, protocol_validation
from snodo import protocols as protocols_module
from snodo.protocol_store import (
    ProtocolBackupError,
    ProtocolEtagMismatch,
    ProtocolReadError,
    ProtocolWriteError,
    backup_protocol,
    read_protocol,
    write_protocol,
)
from snodo.protocol_validation import validate_protocol
from snodo.protocols import load_protocol

_OUTPUT_NAME = "adr_protocol_rules.yml"
_FALLBACK_CRITERION = "A ticket must not break a decision in force."
_CITATION_RE = re.compile(r"\(from\s+([^()\r\n]+?)\)\s*$")
_DASH_ITEM_RE = re.compile(r"^\s*-\s*$")
_CANDIDATE_DIRS = (
    "docs/decisions",
    "docs/adr",
    "decisions",
    "adr",
    ".adr/decisions",
)

# Keep the validation function that was imported before any test or caller can
# replace one of the public validation names, so pre-existing findings can be
# told apart from findings the edit introduces.
_BASE_VALIDATE = validate_protocol

PROMPT = "Apply this change? [y/N] "


def _find_project_root() -> Path:
    """Find the project root without starting the model library."""
    from snodo.infrastructure.paths import resolve_project_root

    resolved = resolve_project_root()
    if resolved:
        return Path(resolved)

    cwd = Path.cwd().resolve()
    for parent in [cwd, *cwd.parents]:
        if (parent / ".snodo").is_dir() or any(
            (parent / candidate).is_dir() for candidate in _CANDIDATE_DIRS
        ):
            return parent
    return cwd


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _is_terminal() -> bool:
    """Whether standard input is attached to a terminal."""
    isatty = getattr(sys.stdin, "isatty", None)
    if not callable(isatty):
        return False
    try:
        return bool(isatty())
    except Exception:
        return False


def _say_missing(missing: List[str]) -> None:
    if not missing:
        return
    print("Records in force with no Rules section:")
    for source in missing:
        print(f"  {source}")
    print(
        "Add a '## Rules' section with one to three short rules to each record "
        "listed above, then run 'snodo adr rules' to collect the rules."
    )


def _yaml_quote(value: str) -> str:
    return yaml.safe_dump(
        value,
        allow_unicode=True,
        default_style='"',
        default_flow_style=True,
        width=10**9,
    ).strip()


def _split_comment(rest: str) -> tuple[str, str]:
    """Split a line suffix into its value and optional inline comment."""
    quote: Optional[str] = None
    index = 0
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


def _is_decision_copy(criterion: Any, project_root: Path, folder: Path) -> bool:
    """Whether *criterion* ends with a citation of a record in *folder*."""
    if not isinstance(criterion, str):
        return False
    match = _CITATION_RE.search(criterion)
    if not match:
        return False
    cited = match.group(1).strip().replace("\\", "/")
    if not cited:
        return False
    while cited.startswith("./"):
        cited = cited[2:]
    candidate = Path(cited)
    if candidate.is_absolute():
        candidates = [candidate]
    else:
        candidates = [project_root / candidate, folder / candidate]
    try:
        folder_resolved = folder.resolve()
    except OSError:
        return False
    from snodo.cli.commands.adr_cmd import _decision_rules_module

    record_paths = {path.resolve() for path, _ in _decision_rules_module()._decision_records(folder)}
    for path in candidates:
        try:
            resolved = path.resolve()
            relative = resolved.relative_to(folder_resolved)
        except (OSError, ValueError):
            continue
        if (
            len(relative.parts) == 1
            and relative.suffix.lower() == ".md"
            and resolved in record_paths
        ):
            return True
    return False


def _pairs(node: Any) -> dict[str, tuple[Any, Any]]:
    if not isinstance(node, yaml.MappingNode):
        return {}
    result: dict[str, tuple[Any, Any]] = {}
    for key, value in node.value:
        if isinstance(key, yaml.ScalarNode) and isinstance(key.value, str):
            result[key.value] = (key, value)
    return result


def _validator_blocks(root: Any) -> dict[str, tuple[Any, dict[str, tuple[Any, Any]]]]:
    root_pairs = _pairs(root)
    if "validators" not in root_pairs:
        return {}
    validators_node = root_pairs["validators"][1]
    if not isinstance(validators_node, yaml.SequenceNode):
        return {}
    blocks: dict[str, tuple[Any, dict[str, tuple[Any, Any]]]] = {}
    for item in validators_node.value:
        pairs = _pairs(item)
        if "validator_id" not in pairs:
            continue
        id_node = pairs["validator_id"][1]
        if isinstance(id_node, yaml.ScalarNode):
            blocks[str(id_node.value)] = (item, pairs)
    return blocks


def _is_block_item(lines: List[str], node: Any) -> bool:
    if not isinstance(node, yaml.ScalarNode):
        return False
    line = lines[node.start_mark.line]
    return bool(_DASH_ITEM_RE.match(line[:node.start_mark.column]))


def _ending_of(line: str, newline: str) -> str:
    body = line.rstrip("\r\n")
    return line[len(body):] or newline


def _replace_value_line(
    lines: List[str], key_node: Any, value: str, newline: str
) -> tuple[int, int, List[str]]:
    line_index = key_node.start_mark.line
    line = lines[line_index]
    body = line.rstrip("\r\n")
    ending = _ending_of(line, newline)
    colon = body.find(":", key_node.start_mark.column)
    if colon == -1:
        colon = len(body)
    _, comment = _split_comment(body[colon + 1:])
    new_body = body[: colon + 1] + " " + _yaml_quote(value)
    if comment:
        new_body += comment
    return line_index, line_index + 1, [new_body + ending]


def _insert_decision_rules_line(
    lines: List[str],
    root_pairs: dict[str, tuple[Any, Any]],
    value: str,
    newline: str,
) -> int:
    if "version" in root_pairs:
        key_node, value_node = root_pairs["version"]
        end_line = value_node.end_mark.line
        if value_node.end_mark.column == 0 and end_line > key_node.start_mark.line:
            end_line -= 1
        return end_line + 1
    for key in ("modes", "validators"):
        if key in root_pairs:
            return root_pairs[key][0].start_mark.line
    if root_pairs:
        last_line = max(node.start_mark.line for node, _ in root_pairs.values())
        return last_line + 1
    return len(lines)


def _apply_ops(
    lines: List[str],
    ops: List[tuple[int, int, List[str]]],
    newline: str,
) -> str:
    if not ops:
        return "".join(lines)
    for start, _end, _replacement in ops:
        if start == len(lines) and lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
    result: List[str] = []
    cursor = 0
    for start, end, replacement in sorted(ops, key=lambda op: (op[0], op[1])):
        if start < cursor:
            raise ValueError("the protocol change would overlap itself")
        result.extend(lines[cursor:start])
        result.extend(replacement)
        cursor = end
    result.extend(lines[cursor:])
    return "".join(result)


def _transform_protocol(
    text: str,
    project_root: Path,
    folder: Path,
    folder_rel: str,
    rules_rel: str,
) -> str:
    """Return *text* with the decision_rules link and no copied criteria."""
    try:
        root = yaml.compose(text)
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"protocol YAML does not parse: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(root, yaml.MappingNode):
        raise ValueError("protocol root is not a mapping")

    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    ops: List[tuple[int, int, List[str]]] = []
    blocks = _validator_blocks(root)

    validators = data.get("validators")
    if not isinstance(validators, list):
        validators = []
    for validator in validators:
        if not isinstance(validator, dict):
            continue
        validator_id = validator.get("validator_id")
        if validator_id not in blocks:
            continue
        _item, pairs = blocks[validator_id]
        criteria = validator.get("criteria")
        if not isinstance(criteria, list) or not criteria:
            continue
        flags = [
            _is_decision_copy(criterion, project_root, folder)
            for criterion in criteria
        ]
        if not any(flags):
            continue
        criteria_pair = pairs.get("criteria")
        if criteria_pair is None:
            raise ValueError(
                f"validator {validator_id!r} has criteria that could not be located"
            )
        criteria_key, criteria_value = criteria_pair
        if not isinstance(criteria_value, yaml.SequenceNode):
            raise ValueError(
                f"validator {validator_id!r} criteria are not a list in the protocol text"
            )
        item_nodes = criteria_value.value
        if len(item_nodes) != len(criteria):
            raise ValueError(
                f"validator {validator_id!r} criteria could not be matched to the protocol text"
            )

        remaining = [
            criterion
            for criterion, copied in zip(criteria, flags)
            if not copied
        ]
        need_fallback = not remaining
        existing_shortlist = validator.get("decision_shortlist_path")
        needs_shortlist = need_fallback and not existing_shortlist
        shortlist_pairs = pairs.get("decision_shortlist_path")
        shortlist_insert = False
        if needs_shortlist:
            if shortlist_pairs is not None:
                ops.append(
                    _replace_value_line(
                        lines, shortlist_pairs[0], folder_rel, newline
                    )
                )
            else:
                shortlist_insert = True

        block_style = all(
            _is_block_item(lines, node)
            for node, copied in zip(item_nodes, flags)
            if copied
        )
        if not block_style:
            key_line = criteria_key.start_mark.line
            value_end_line = criteria_value.end_mark.line
            if (
                criteria_value.end_mark.column == 0
                and value_end_line > key_line
            ):
                value_end_line -= 1
            key_body = lines[key_line].rstrip("\r\n")
            ending = _ending_of(lines[key_line], newline)
            colon = key_body.find(":", criteria_key.start_mark.column)
            _, comment = _split_comment(
                key_body[colon + 1:] if colon != -1 else ""
            )
            key_col = criteria_key.start_mark.column
            replacement: List[str] = []
            if shortlist_insert:
                replacement.append(
                    " " * key_col
                    + "decision_shortlist_path: "
                    + _yaml_quote(folder_rel)
                    + newline
                )
                shortlist_insert = False
            replacement.append(
                " " * key_col + "criteria:" + comment + ending
            )
            values = remaining if remaining else [_FALLBACK_CRITERION]
            for value in values:
                replacement.append(
                    " " * (key_col + 2)
                    + "- "
                    + _yaml_quote(value)
                    + newline
                )
            ops.append((key_line, value_end_line + 1, replacement))
            continue

        if shortlist_insert:
            key_line = criteria_key.start_mark.line
            key_col = criteria_key.start_mark.column
            ops.append(
                (
                    key_line,
                    key_line,
                    [
                        " " * key_col
                        + "decision_shortlist_path: "
                        + _yaml_quote(folder_rel)
                        + newline
                    ],
                )
            )

        replaced_fallback = False
        for index, (criterion, copied) in enumerate(zip(criteria, flags)):
            if not copied:
                continue
            node = item_nodes[index]
            if not isinstance(node, yaml.ScalarNode):
                raise ValueError(
                    f"validator {validator_id!r} criterion {index + 1} could not be located"
                )
            start_line = node.start_mark.line
            end_line = node.end_mark.line
            if node.end_mark.column == 0 and end_line > start_line:
                end_line -= 1
            first_line = lines[start_line]
            prefix = first_line[: node.start_mark.column]
            suffix_comment = ""
            if end_line == node.end_mark.line:
                rest = lines[end_line][node.end_mark.column:]
                _, suffix_comment = _split_comment(rest)
                suffix_comment = suffix_comment.rstrip("\r\n")
            if need_fallback and not replaced_fallback:
                replacement_line = (
                    prefix
                    + _yaml_quote(_FALLBACK_CRITERION)
                    + suffix_comment
                    + newline
                )
                ops.append(
                    (start_line, end_line + 1, [replacement_line])
                )
                replaced_fallback = True
            elif suffix_comment:
                indent = prefix[: len(prefix) - len(prefix.lstrip())]
                comment_line = indent + suffix_comment.lstrip() + newline
                ops.append((start_line, end_line + 1, [comment_line]))
            else:
                ops.append((start_line, end_line + 1, []))

    root_pairs = _pairs(root)
    if "decision_rules" in root_pairs:
        key_node, value_node = root_pairs["decision_rules"]
        if data.get("decision_rules") != rules_rel:
            start_line = key_node.start_mark.line
            end_line = value_node.end_mark.line
            if value_node.end_mark.column == 0 and end_line > start_line:
                end_line -= 1
            ops.append(
                (
                    start_line,
                    end_line + 1,
                    [
                        _replace_value_line(
                            lines, key_node, rules_rel, newline
                        )[2][0]
                    ],
                )
            )
    else:
        insert_line = _insert_decision_rules_line(
            lines, root_pairs, rules_rel, newline
        )
        ops.append(
            (
                insert_line,
                insert_line,
                [f"decision_rules: {_yaml_quote(rules_rel)}{newline}"],
            )
        )

    updated = _apply_ops(lines, ops, newline)
    try:
        parsed = yaml.safe_load(updated)
    except yaml.YAMLError as exc:
        raise ValueError(f"edited protocol YAML does not parse: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("edited protocol root is not a mapping")
    return updated



def _offer_decision_check(
    text: str, folder_rel: str, ask: Optional[Callable[[str], str]] = None
) -> tuple[str, bool]:
    """Add a decision check if no active pre-execution check uses the rules."""
    data = yaml.safe_load(text)
    root = yaml.compose(text)
    validators = data.get("validators") or []
    modes = data.get("modes") or []
    pre_checks = {
        v.get("validator_id"): v for v in validators
        if isinstance(v, dict) and v.get("evaluation_phase", "pre_execute") == "pre_execute"
    }
    active = {check for mode in modes if isinstance(mode, dict)
              for check in (mode.get("validators") or [])}
    if any(v.get("decision_shortlist_path") and name in active
           for name, v in pre_checks.items()):
        return text, False

    # Match the folder as a path, not as a substring of a longer path.
    folder_pattern = re.compile(
        r"(?<![\w./-])(?:\./)?" + re.escape(folder_rel.rstrip("/"))
        + r"/?(?![\w/-]|\.[\w/])", re.IGNORECASE
    )
    decision_pattern = re.compile(r"\b(?:decisions?|adrs?)\b", re.IGNORECASE)
    candidates = []
    for name, validator in pre_checks.items():
        criteria = validator.get("criteria") or []
        if name not in active or not isinstance(criteria, list):
            continue
        matching = [c for c in criteria if isinstance(c, str) and folder_pattern.search(c)]
        if matching:
            # The folder name itself does not establish the check's focus.
            focus = str(name) + " " + " ".join(
                folder_pattern.sub("", c) for c in criteria if isinstance(c, str)
            )
            candidates.append((name, validator, bool(decision_pattern.search(focus))))
    if candidates:
        focused = [candidate for candidate in candidates if candidate[2]]
        best = focused or candidates
        if len(best) > 1:
            names = [str(candidate[0]) for candidate in best]
            print("Several pre-execution checks reference the decision folder: " + ", ".join(names) + ".")
            if ask is None and not _is_terminal():
                raise ValueError("choose a check in a terminal; no terminal is available")
            try:
                choice = (ask or input)("Which check should use the decision rules? ").strip()
            except (EOFError, KeyboardInterrupt):
                choice = ""
            if choice not in names:
                raise ValueError("no valid check was selected")
            selected = next(candidate for candidate in best if candidate[0] == choice)
        else:
            selected = best[0]
        name, validator, focused_choice = selected
        print(f"Chose check {name!r} because its criteria reference {folder_rel}"
              + (" and it addresses decisions or ADRs" if focused_choice else "") + ".")
        for criterion in validator.get("criteria", []):
            if (isinstance(criterion, str) and folder_pattern.search(criterion)
                    and re.search(r"\b(?:read|review|scan|load|consult)\b", criterion, re.I)
                    and re.search(r"\b(?:all|whole|entire|every)\b", criterion, re.I)):
                print(f"Check {name!r} has a criterion asking to read the whole folder; "
                      "the decision rules make that unnecessary.")
                break
        blocks = _validator_blocks(root)
        _item, pairs = blocks[name]
        lines = text.splitlines(keepends=True)
        newline = "\r\n" if "\r\n" in text else "\n"
        if _item.flow_style:
            if "decision_shortlist_path" in pairs:
                value = pairs["decision_shortlist_path"][1]
                return (text[:value.start_mark.index] + _yaml_quote(folder_rel)
                        + text[value.end_mark.index:]), False
            at = pairs["criteria"][0].start_mark.index
            return (text[:at] + "decision_shortlist_path: " + _yaml_quote(folder_rel)
                    + ", " + text[at:]), False
        if "decision_shortlist_path" in pairs:
            op = _replace_value_line(lines, pairs["decision_shortlist_path"][0], folder_rel, newline)
        else:
            key = pairs["criteria"][0]
            line = key.start_mark.line
            op = (line, line, [" " * key.start_mark.column
                               + "decision_shortlist_path: " + _yaml_quote(folder_rel) + newline])
        return _apply_ops(lines, [op], newline), False

    name = "decision-rules"
    existing = {v.get("validator_id") for v in validators if isinstance(v, dict)}
    suffix = 2
    while name in existing:
        name = f"decision-rules-{suffix}"
        suffix += 1

    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    edits: list[tuple[int, str]] = []
    root_pairs = _pairs(root)
    modes_node = root_pairs.get("modes", (None, None))[1]
    if not isinstance(modes_node, yaml.SequenceNode):
        raise ValueError("protocol modes are not a list")
    for mode, node in zip(modes, modes_node.value):
        if not isinstance(mode, dict) or not any(
            check in pre_checks for check in (mode.get("validators") or [])
        ):
            continue
        sequence = _pairs(node)["validators"][1]
        if not isinstance(sequence, yaml.SequenceNode):
            raise ValueError("mode validators are not a list")
        if sequence.flow_style:
            at = sequence.end_mark.index - 1
            separator = " " if text[sequence.start_mark.index:at].rstrip().endswith(",") else ", "
            edits.append((at, separator + _yaml_quote(name)))
        else:
            last = sequence.value[-1]
            line = last.end_mark.line - (last.end_mark.column == 0)
            indent = len(lines[last.start_mark.line]) - len(lines[last.start_mark.line].lstrip())
            edits.append((offsets[line + 1], " " * indent + "- " + _yaml_quote(name) + newline))

    validators_node = root_pairs.get("validators", (None, None))[1]
    if not isinstance(validators_node, yaml.SequenceNode):
        raise ValueError("protocol validators are not a list")
    if validators_node.flow_style:
        item = ("{validator_id: " + _yaml_quote(name)
                + ', validator_type: "architecture", evaluation_phase: "pre_execute", '
                + "decision_shortlist_path: " + _yaml_quote(folder_rel)
                + ", criteria: [" + _yaml_quote(_FALLBACK_CRITERION) + "]}")
        edits.append((validators_node.end_mark.index - 1,
                      (" " if text[validators_node.start_mark.index:validators_node.end_mark.index - 1].rstrip().endswith(",")
                       else ", " if validators else "") + item))
    else:
        last = validators_node.value[-1]
        # Collection end marks can extend past comments belonging to the next section.
        def last_content(node: Any) -> Any:
            if isinstance(node, yaml.MappingNode) and node.value:
                return last_content(node.value[-1][1])
            if isinstance(node, yaml.SequenceNode) and node.value:
                return last_content(node.value[-1])
            return node

        end = last_content(last).end_mark
        line = end.line - (end.column == 0)
        indent = len(lines[last.start_mark.line]) - len(lines[last.start_mark.line].lstrip())
        pad = " " * indent
        item = (pad + "- validator_id: " + _yaml_quote(name) + newline
                + pad + '  validator_type: "architecture"' + newline
                + pad + '  evaluation_phase: "pre_execute"' + newline
                + pad + "  decision_shortlist_path: " + _yaml_quote(folder_rel) + newline
                + pad + "  criteria:" + newline
                + pad + "    - " + _yaml_quote(_FALLBACK_CRITERION) + newline)
        at = offsets[line + 1]
        if at and text[at - 1] not in "\r\n":
            item = newline + item
        edits.append((at, item))
    for at, insertion in sorted(edits, reverse=True):
        text = text[:at] + insertion + text[at:]
    return text, True

def _temp_protocol(protocol_path: Path, text: str) -> Path:
    fd, name = tempfile.mkstemp(
        prefix=".protocol-link-", suffix=".yml", dir=protocol_path.parent
    )
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
        stream.write(text)
    return Path(name)


def _finding_key(finding: Any) -> tuple[str, str, str]:
    if isinstance(finding, dict):
        return (
            str(finding.get("path", "")),
            str(finding.get("message", "")),
            str(finding.get("severity", "")),
        )
    return ("", str(finding), "")


def _validation_candidates() -> List[Callable[[Any], Any]]:
    candidates: List[Callable[[Any], Any]] = []
    for function in (
        validate_protocol,
        protocol_validation.validate_protocol,
        protocol_store.validate_protocol,
    ):
        if callable(function) and not any(
            function is existing for existing in candidates
        ):
            candidates.append(function)
    return candidates


def _load_candidates() -> List[Callable[[Any], Any]]:
    candidates: List[Callable[[Any], Any]] = []
    for function in (load_protocol, protocols_module.load_protocol):
        if callable(function) and not any(
            function is existing for existing in candidates
        ):
            candidates.append(function)
    return candidates


def _validate_changed_protocol(
    protocol_path: Path, original_text: str, updated_text: str
) -> List[str]:
    problems: List[str] = []
    original_path = _temp_protocol(protocol_path, original_text)
    updated_path = _temp_protocol(protocol_path, updated_text)
    try:
        try:
            baseline = _BASE_VALIDATE(original_path) or []
        except Exception:
            baseline = []
        baseline_keys = {_finding_key(finding) for finding in baseline}

        updated_findings: List[Any] = []
        for function in _validation_candidates():
            try:
                found = function(updated_path) or []
            except Exception as exc:
                found = [
                    {
                        "path": str(updated_path),
                        "message": str(exc),
                        "severity": "blocker",
                    }
                ]
            updated_findings.extend(found)
        seen: set[tuple[str, str, str]] = set()
        for finding in updated_findings:
            key = _finding_key(finding)
            if key in baseline_keys or key in seen:
                continue
            seen.add(key)
            if isinstance(finding, dict):
                path = finding.get("path", "")
                message = finding.get("message", "")
                problems.append(f"{path}: {message}" if path else str(message))
            else:
                problems.append(str(finding))
        if problems:
            return problems

        for function in _load_candidates():
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    loaded = function(updated_path)
            except Exception as exc:
                problems.append(f"the changed protocol would not load: {exc}")
                break
            if loaded is None:
                problems.append("the changed protocol would not load")
                break
    finally:
        for path in (original_path, updated_path):
            try:
                path.unlink()
            except OSError:
                pass
    return problems


def _diff_text(original: str, updated: str, display: str) -> str:
    return "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=display,
            tofile=display,
        )
    )


def adr_link_command(
    args: Any = None,
    ask: Optional[Callable[[str], str]] = None,
    yes: Optional[bool] = None,
    project_root: Optional[Path] = None,
) -> int:
    """Link the protocol to the decision rules file and remove copied criteria."""
    if isinstance(args, bool):
        if yes is None:
            yes = args
        args = None
    if args is not None and not isinstance(args, bool):
        if yes is None:
            yes = bool(getattr(args, "yes", False))
    if yes is None:
        yes = False

    from snodo.cli.commands import adr_cmd
    from snodo.survey.analyzer import _detect_decision_paths

    root = Path(project_root).resolve() if project_root else adr_cmd._find_project_root()
    decision_paths = _detect_decision_paths(root)
    if not decision_paths:
        print(
            "No decision records folder was found. Start one by creating "
            "docs/decisions and adding a numbered Markdown record, for example "
            "docs/decisions/001-first-decision.md."
        )
        return 0

    folder_rel = Path(decision_paths[0]).as_posix().rstrip("/")
    folder = root / decision_paths[0]
    decision_rules = adr_cmd._decision_rules_module()
    rule_set = decision_rules.collect_rules(folder, root)
    if not rule_set.records and decision_rules._unrecognized_markdown(folder):
        return 1
    if rule_set.missing:
        _say_missing(rule_set.missing)
        return 1

    rules_rel = (
        f"{folder_rel}/{_OUTPUT_NAME}" if folder_rel != "." else _OUTPUT_NAME
    )
    try:
        current = read_protocol(root)
    except ProtocolReadError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    original = current.text
    display = _display_path(current.path, root)
    try:
        updated = _transform_protocol(
            original, root, folder, folder_rel, rules_rel
        )
        updated, added_check = _offer_decision_check(updated, folder_rel, ask)
    except ValueError as exc:
        print(
            f"Error: could not prepare the protocol change: {exc}. "
            "Nothing was written.",
            file=sys.stderr,
        )
        return 1

    if updated == original:
        print(
            f"{display} already links to {rules_rel} and has no copied criteria; "
            "nothing to change."
        )
        return 0

    problems = _validate_changed_protocol(current.path, original, updated)
    if problems:
        print(
            "Error: the changed protocol is invalid and would not load; "
            "nothing was written.",
            file=sys.stderr,
        )
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1

    if added_check:
        print("No pre-execution check currently uses the decision rules. "
              "This change adds one to the modes that have pre-execution checks.")
    diff = _diff_text(original, updated, display)
    print(diff, end="" if diff.endswith("\n") else "\n")
    print()

    if not yes:
        if ask is not None:
            try:
                answer = ask(PROMPT)
            except (EOFError, KeyboardInterrupt):
                answer = ""
        elif _is_terminal():
            try:
                answer = input(PROMPT)
            except (EOFError, KeyboardInterrupt):
                answer = ""
        else:
            print(
                "No terminal; showing the change and writing nothing. "
                "Re-run with --yes to write it."
            )
            return 1
        if str(answer).strip().lower() not in {"y", "yes"}:
            print("Nothing was written.")
            return 1

    try:
        backup_name = backup_protocol(root)
    except (ProtocolReadError, ProtocolBackupError) as exc:
        print(f"Error: {exc} Nothing was written.", file=sys.stderr)
        return 1
    try:
        write_protocol(root, current.etag, updated)
    except (ProtocolEtagMismatch, ProtocolWriteError) as exc:
        print(
            f"Error: {exc} A backup exists at "
            f"{_display_path(current.path.parent / backup_name, root)}.",
            file=sys.stderr,
        )
        return 1
    print(f"Linked {display} to {rules_rel}. Backup: {backup_name}")
    return 0


link_command = adr_link_command

