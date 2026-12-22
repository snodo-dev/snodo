"""Display paths from task specs without importing the engine.

packages/snodo-engine/src/snodo/engine/task_owned_paths.py owns the line format; this reader mirrors it for display only.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from snodo.web.task_spec import read_task_spec

_SPEC_LINE = re.compile(
    r"^\s*Files that may change(?:\s*\([^)]*\))?\s*:\s*(.*)$", re.IGNORECASE
)
_TOKEN = re.compile(r"`([^`]+)`|\([^)]*\)|([^,\s`]+)")


def owned_files(project_path: str | Path, plan_name: str, task_id: str) -> list[str]:
    """Return up to 40 safe, project-relative paths named in the task spec."""
    try:
        spec = read_task_spec(project_path, plan_name, task_id)
        if not spec:
            return []
        line = next((line for line in spec.splitlines() if line.strip()), "")
        match = _SPEC_LINE.match(line)
        if not match:
            return []
        root = Path(project_path).resolve()
        paths: list[str] = []
        for token in _TOKEN.finditer(match.group(1)):
            path = (
                (token.group(1) or token.group(2) or "").rstrip(".").replace("\\", "/")
            )
            if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
                continue
            pure = PurePosixPath(path)
            if ".." in pure.parts or not pure.parts:
                continue
            try:
                if not (root / str(pure)).resolve().is_relative_to(root):
                    continue
            except (OSError, RuntimeError, ValueError):
                continue
            paths.append(str(pure))
            if len(paths) == 40:
                break
        return paths
    except Exception:
        return []
