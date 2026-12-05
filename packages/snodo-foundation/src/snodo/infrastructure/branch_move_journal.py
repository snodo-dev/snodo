"""Persist snodo-owned branch moves in the repository's Git common directory.

This journal guards against accidents and against coders working through
snodo's tools. A coder with full host file access can in principle write any
file, so this is not a defence against that.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

_logger = logging.getLogger(__name__)
_MAX_ENTRIES = 1000
_JOURNAL_NAME = "snodo-branch-move-journal.jsonl"


def _journal_path(project_root: str | Path) -> Path:
    root = Path(project_root).resolve()
    git_executable = shutil.which("git")
    if git_executable is None:
        raise FileNotFoundError("git executable not found")
    result = subprocess.run(
        [git_executable, "rev-parse", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    common = Path(result.stdout.strip())
    if not common.is_absolute():
        common = root / common
    return common.resolve() / _JOURNAL_NAME


def _read_entries(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    entries: list[dict[str, Any]] = []
    for line in text.splitlines():
        item = json.loads(line)
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("branch"), str)
            or not isinstance(item.get("head_sha"), str)
            or not isinstance(item.get("time"), (int, float))
        ):
            raise ValueError("invalid branch move journal entry")
        entries.append(item)
    return entries


def _write_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for item in entries:
                handle.write(json.dumps(item, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def record_move(project_root: str | Path, branch: str, head_sha: str) -> None:
    """Record a snodo-owned branch move; failures are logged and ignored."""
    try:
        path = _journal_path(project_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with (path.parent / f".{_JOURNAL_NAME}.lock").open("a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            entries = _read_entries(path) if path.exists() else []
            entries.append({"time": time.time(), "branch": branch, "head_sha": head_sha})
            _write_entries(path, entries[-_MAX_ENTRIES:])
    except Exception:
        _logger.debug("Could not record snodo branch move", exc_info=True)


def is_snodo_move(
    project_root: str | Path, branch: str, head_sha: str, since: float
) -> bool:
    """Return whether this branch and head were journaled at or after *since*."""
    try:
        path = _journal_path(project_root)
        with (path.parent / f".{_JOURNAL_NAME}.lock").open("a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_SH)
            return any(
                entry["branch"] == branch
                and entry["head_sha"] == head_sha
                and entry["time"] >= since
                for entry in _read_entries(path)
            )
    except Exception:
        return False
