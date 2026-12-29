"""Read the first task's change for the outcome screen.

A merged task is read from git between the merge event's ``base_sha`` and
``merge_sha`` because a clean merge deletes the task branch.  A task that was
not merged is still read from its preserved branch through ``task_diff``.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_GIT_TIMEOUT_SECONDS = 5
_HEX_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{4,64}$")


@dataclass(frozen=True)
class Diff:
    """The task's change, shortened when long, and the full-view command."""

    patch: str
    stat: str = ""
    truncated: bool = False
    command: str = ""


def _strip_known_root(text: str, project_root: str | Path | None) -> str:
    if not project_root:
        return text
    try:
        roots = {str(Path(project_root).expanduser()), str(Path(project_root).expanduser().resolve())}
    except (OSError, RuntimeError):
        roots = {str(Path(project_root).expanduser())}
    for root in sorted((value for value in roots if len(value) > 1), key=len, reverse=True):
        text = text.replace(root.rstrip("/") + "/", "")
        text = text.replace(root.rstrip("/"), ".")
    return text


def _run_git(project_root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    """Run one read-only git query with an argv list, never a shell."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    command = ["git", "-C", str(project_root), *args]
    try:
        return subprocess.run(  # noqa: S603, S607 - fixed argv, no shell; git comes from PATH
            command,
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _commit_id(value: Any) -> str | None:
    """Return a hexadecimal commit id, or None when the value is not one."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not _HEX_COMMIT_RE.fullmatch(text):
        return None
    return text


def _short_commit(project_root: Path, commit_id: str) -> str | None:
    result = _run_git(project_root, "rev-parse", "--short=7", commit_id)
    if result is None or result.returncode != 0:
        return None
    short = result.stdout.strip()
    if not short or not _HEX_COMMIT_RE.fullmatch(short):
        return None
    return short


def _read_merged_diff(
    project_root: Path,
    base_sha: Any,
    merge_sha: Any,
    max_lines: int,
) -> Diff | None:
    base = _commit_id(base_sha)
    merge = _commit_id(merge_sha)
    if base is None or merge is None:
        return None
    short_base = _short_commit(project_root, base)
    short_merge = _short_commit(project_root, merge)
    if short_base is None or short_merge is None:
        return None
    stat_result = _run_git(project_root, "diff", "--stat", base, merge)
    patch_result = _run_git(project_root, "diff", "--no-ext-diff", base, merge)
    if stat_result is None or patch_result is None:
        return None
    if stat_result.returncode != 0 or patch_result.returncode != 0:
        return None
    patch = _strip_known_root(patch_result.stdout, project_root)
    stat = _strip_known_root(stat_result.stdout, project_root)
    if not patch and not stat:
        return None
    truncated = False
    lines = patch.splitlines()
    if max_lines and len(lines) > max_lines:
        patch = "\n".join(lines[:max_lines])
        truncated = True
    return Diff(
        patch=patch,
        stat=stat,
        truncated=truncated,
        command=f"git diff {short_base} {short_merge}",
    )


def _read_diff(
    project_root: Path,
    try_id: str,
    branch: str | None,
    halt_entry: dict[str, Any] | None,
    max_lines: int,
    *,
    base_sha: Any = None,
    merge_sha: Any = None,
    merged: bool = False,
) -> Diff | None:
    if merged or base_sha is not None or merge_sha is not None:
        return _read_merged_diff(project_root, base_sha, merge_sha, max_lines)
    try:
        from snodo.cli.commands.task_diff import task_diff
    except Exception:
        return None
    failure_entry = {"branch": branch} if branch else {}
    try:
        payload = task_diff(
            str(project_root),
            try_id,
            failure_entry,
            halt_entry if isinstance(halt_entry, dict) else {},
            max_lines,
        )
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("message"):
        return None
    patch = payload.get("patch")
    stat = payload.get("stat")
    if not isinstance(patch, str):
        patch = ""
    if not isinstance(stat, str):
        stat = ""
    if not patch and not stat:
        return None
    patch = _strip_known_root(patch, project_root)
    stat = _strip_known_root(stat, project_root)
    return Diff(
        patch=patch,
        stat=stat,
        truncated=bool(payload.get("truncated")),
        command=f"snodo task show {try_id} --diff --max-diff-lines 0",
    )
