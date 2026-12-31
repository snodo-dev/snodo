"""Warnings for plan task specs edited by hand after a task was tried.

A deliberate replacement through ``generate_spec(..., replace=True)`` updates
the task's recorded ``spec_hash`` in ``status.json``. A hand edit of the spec
file does not, so the repeat still uses the earlier text and keeps the same
retry budget. For a plan whose spec files were written by hand there is no
recorded ``spec_hash``; the text kept with the tried task in
``.snodo/tasks/<task_id>/state.json`` is the one a repeat uses. This module
names both situations in the plan check's warnings; it changes neither the
text used nor the number of tries.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any, List, Optional

_TASK_STATE_ID = re.compile(r"[A-Za-z0-9_.-]+\Z")


def _normalize_spec(spec: str) -> str:
    """Normalize a spec exactly as ``generate_spec`` does before hashing."""
    return spec.strip().replace("\r\n", "\n")


def _spec_hash(spec: str) -> str:
    """Hash a spec exactly as ``generate_spec`` records it in status.json."""
    return hashlib.sha256(_normalize_spec(spec).encode()).hexdigest()[:16]


def _spec_path(plan_dir: Path, task_id: str) -> Optional[Path]:
    """Return the task's spec path, or None when the id has no usable wave."""
    if "." not in task_id:
        return None
    wave_str = task_id.split(".", 1)[0]
    try:
        wave_num = int(wave_str)
    except ValueError:
        return None
    return plan_dir / f"wave_{wave_num}" / f"{task_id}_task.md"


def _snodo_dir(plan_dir: Path) -> Optional[Path]:
    """Return the ``.snodo`` directory containing *plan_dir*."""
    current = Path(plan_dir)
    for candidate in (current, *current.parents):
        if candidate.name == ".snodo":
            return candidate
    return None


def _kept_spec_text(plan_dir: Path, task_id: str) -> Optional[str]:
    """Return the spec text kept with a tried task, or None when unreadable."""
    if not _TASK_STATE_ID.match(task_id) or task_id in (".", ".."):
        return None
    snodo_dir = _snodo_dir(plan_dir)
    if snodo_dir is None:
        return None
    state_file = snodo_dir / "tasks" / task_id / "state.json"
    try:
        if not state_file.is_file():
            return None
        data = json.loads(state_file.read_text())
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    kept = data.get("description")
    if not isinstance(kept, str) or not kept.strip():
        return None
    return kept


def _entry_status_and_hash(entry: Any) -> tuple[str, Optional[str]]:
    """Read the status and optional recorded spec hash from a task entry."""
    if isinstance(entry, str):
        return entry, None
    if not isinstance(entry, dict):
        return "pending", None
    status = entry.get("status", "pending")
    if not isinstance(status, str):
        status = "pending"
    recorded_hash = entry.get("spec_hash")
    if not isinstance(recorded_hash, str) or not recorded_hash:
        recorded_hash = None
    return status, recorded_hash


def edited_spec_warnings(
    plan_dir: Path,
    status_data: Optional[dict[str, Any]] = None,
) -> List[str]:
    """Return one warning per tried, unfinished task whose file differs.

    With a recorded hash the file is compared against it. Without one, the
    file is compared with the text kept with the task in
    ``.snodo/tasks/<task_id>/state.json`` when that text can be read. A pending
    task (never started), a completed task, a missing or unreadable kept text,
    or a matching spec file produces no warning. The comparison uses the same
    normalization as ``generate_spec``, so line-ending and surrounding
    whitespace differences do not count as changes.
    """
    if status_data is None:
        status_file = Path(plan_dir) / "status.json"
        if not status_file.is_file():
            return []
        try:
            status_data = json.loads(status_file.read_text())
        except (OSError, UnicodeError, json.JSONDecodeError):
            return []

    tasks = status_data.get("tasks", {}) if isinstance(status_data, dict) else {}
    if not isinstance(tasks, dict):
        return []

    warnings: List[str] = []
    for task_id in sorted(tasks):
        status, recorded_hash = _entry_status_and_hash(tasks[task_id])
        if status in ("pending", "completed"):
            continue
        spec_file = _spec_path(Path(plan_dir), str(task_id))
        if spec_file is None or not spec_file.is_file():
            continue
        try:
            spec_text = spec_file.read_text()
        except (OSError, UnicodeError):
            continue
        if recorded_hash is not None:
            if _spec_hash(spec_text) == recorded_hash:
                continue
            reason = "differs from the recorded spec_hash"
        else:
            kept_text = _kept_spec_text(Path(plan_dir), str(task_id))
            if kept_text is None or _spec_hash(spec_text) == _spec_hash(kept_text):
                continue
            reason = "differs from the text kept with the earlier try"
        warnings.append(
            f"Task '{task_id}' was tried before and is not completed: its spec "
            f"file {reason}, so a repeat would use the earlier text. Only "
            "generate_spec with replace=true makes the new text count."
        )
    return warnings
