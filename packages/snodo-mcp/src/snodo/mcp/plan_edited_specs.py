"""Warnings for plan task specs edited by hand after a task was tried.

A deliberate replacement through ``generate_spec(..., replace=True)`` updates
the task's recorded ``spec_hash`` in ``status.json``. A hand edit of the spec
file does not, so the repeat still uses the earlier text and keeps the same
retry budget. This module names that situation in the plan check's warnings;
it changes neither the text used nor the number of tries.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, List, Optional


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


def edited_spec_warnings(
    plan_dir: Path,
    status_data: Optional[dict[str, Any]] = None,
) -> List[str]:
    """Return one warning per tried, unfinished task whose file differs.

    A task with no recorded hash, a pending task (never started), a completed
    task, or a missing spec file produces no warning. The comparison uses the
    same normalized hash as ``generate_spec``, so line-ending and surrounding
    whitespace differences hash the same way on both sides.
    """
    if status_data is None:
        status_file = Path(plan_dir) / "status.json"
        if not status_file.is_file():
            return []
        try:
            status_data = json.loads(status_file.read_text())
        except (OSError, json.JSONDecodeError):
            return []

    tasks = status_data.get("tasks", {}) if isinstance(status_data, dict) else {}
    if not isinstance(tasks, dict):
        return []

    warnings: List[str] = []
    for task_id in sorted(tasks):
        entry = tasks[task_id]
        if not isinstance(entry, dict):
            continue
        status = entry.get("status", "pending")
        if status in ("pending", "completed"):
            continue
        recorded_hash = entry.get("spec_hash")
        if not isinstance(recorded_hash, str) or not recorded_hash:
            continue
        spec_file = _spec_path(Path(plan_dir), str(task_id))
        if spec_file is None or not spec_file.is_file():
            continue
        try:
            spec_text = spec_file.read_text()
        except OSError:
            continue
        if _spec_hash(spec_text) == recorded_hash:
            continue
        warnings.append(
            f"Task '{task_id}' was tried before and is not completed: its spec "
            "file differs from the recorded spec_hash, so a repeat would use the "
            "earlier text. Only generate_spec with replace=true makes the new "
            "text count."
        )
    return warnings
