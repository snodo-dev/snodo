"""Record and replay the observable inputs used by a validator judge."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from snodo.coders.read_memory import _canonical_rel_path
from snodo.tools.workspace import PathValidationError
from snodo.validators import decision_shortlist
from snodo.validators.plugin_tool_support import execute_builtin_tool

OBSERVABLE_TOOLS = frozenset({"read_file", "list_files", "summarize_directory"})


def _canonical_args(tool: str, args: Mapping[str, Any], root: Path) -> dict[str, Any]:
    result = dict(args)
    key = "path" if tool == "read_file" else "directory"
    value = result.get(key, ".")
    result[key] = _canonical_rel_path(value, root)
    if tool != "read_file" and result[key] == ".":
        result.pop(key)
    return result


def build_observation(tool: str, arguments: Mapping[str, Any], result: Any,
                      project_root: str | Path) -> dict[str, Any] | None:
    """Build a JSON-safe observation, or None when the outcome is unrecordable."""
    if tool not in OBSERVABLE_TOOLS:
        return None
    try:
        from_exception = isinstance(result, BaseException)
        if from_exception and isinstance(result, FileNotFoundError):
            outcome = "missing"
        elif from_exception and isinstance(result, PathValidationError):
            outcome = "refused"
        elif from_exception:
            return None
        else:
            outcome = "ok"
        entry: dict[str, Any] = {
            "tool": tool,
            "arguments": _canonical_args(tool, arguments, Path(project_root).resolve()),
            "outcome": outcome,
        }
        if outcome == "ok":
            raw = result.encode("utf-8") if isinstance(result, str) else bytes(result)
            entry["sha256"] = hashlib.sha256(raw).hexdigest()
        return entry
    except Exception:
        return None


def build_shortlist_entry(
    directory: str, limit: int, shortlist: list[Mapping[str, str]],
    records: list[Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """Build a stable digest entry for rendered decision records and titles."""
    rendered = [{key: item.get(key, "") for key in ("path", "title", "status", "excerpt")} for item in shortlist]
    titles = None if records is None else [
        {key: item.get(key, "") for key in ("path", "title", "status")} for item in records
    ]
    payload = json.dumps({"shortlist": rendered, "records": titles}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {"kind": "shortlist", "directory": directory, "limit": limit, "sha256": hashlib.sha256(payload.encode()).hexdigest()}


def replay_read_set(entries: list[Mapping[str, Any]], workspace: Any, git: Any,
                    task_spec_text: str) -> bool:
    """Return whether every recorded observation still reproduces exactly."""
    if not entries:
        return False
    try:
        root = Path(workspace.project_root).resolve()
        seen: set[str] = set()
        for entry in entries:
            if entry.get("kind") == "shortlist":
                directory, limit = entry["directory"], entry["limit"]
                ranked = decision_shortlist.rank_decision_records(task_spec_text, workspace, directory)[:limit]
                records = decision_shortlist.decision_record_titles(workspace, directory)
                if build_shortlist_entry(directory, limit, ranked, records) != dict(entry):
                    return False
                continue
            tool = entry.get("tool")
            if tool not in OBSERVABLE_TOOLS:
                return False
            args = entry.get("arguments")
            if not isinstance(args, dict):
                return False
            canonical = _canonical_args(tool, args, root)
            unique = json.dumps([tool, canonical], sort_keys=True)
            if unique in seen:
                continue
            seen.add(unique)
            try:
                result = execute_builtin_tool(tool, canonical, workspace, git)
            except (FileNotFoundError, PathValidationError) as exc:
                result = exc
            actual = build_observation(tool, canonical, result, root)
            if actual != dict(entry):
                return False
        return True
    except Exception:
        return False
