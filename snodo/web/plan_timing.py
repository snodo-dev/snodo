"""Read timing information from a task's current and archived records."""

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


_TASK_ID = re.compile(r"[A-Za-z0-9_.-]+\Z")


def _timestamp(value: Any) -> int | float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def read_task_runs(project_path: str | Path, task_id: str) -> list[dict[str, Any]]:
    """Return all readable task records ordered by start time, without plan filtering."""
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id) or ".." in task_id:
        return []
    tasks_dir = Path(project_path) / ".snodo" / "tasks"
    task_dir = tasks_dir / task_id
    try:
        root = task_dir.resolve()
        if root.parent != tasks_dir.resolve():
            return []
        paths = [(path, "attempt") for path in (task_dir / "attempts").glob("*.json")]
        paths.append((task_dir / "state.json", "current"))
        runs = []
        for path, source in paths:
            try:
                if not path.resolve().is_relative_to(root):
                    continue
                record = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(record, dict):
                    continue
                halt = record.get("halt")
                runs.append({
                    "started_at": _timestamp(record.get("started_at")),
                    "completed_at": _timestamp(record.get("completed_at")),
                    "status": record.get("status"),
                    "halt_status": halt.get("status") if isinstance(halt, dict) else None,
                    "source": source,
                })
            except (OSError, UnicodeError, ValueError, RuntimeError):
                continue
        runs.sort(key=lambda run: (run["started_at"] is None, run["started_at"] or 0))
        return runs
    except (OSError, RuntimeError):
        return []
