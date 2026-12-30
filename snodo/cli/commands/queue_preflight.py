"""Read-only checkout checks run before a queue starts."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

_FULL_SHA = re.compile(r"[0-9a-fA-F]{40}")
_LOW_DISK_BYTES = 10 * 1024**3


def _disk_space_warning(project_root: Path | str) -> str | None:
    """Warn when the disk that holds the worktrees has little space left."""
    try:
        from snodo.infrastructure.worktree import worktree_dir

        path = worktree_dir(str(project_root))
        while not path.exists():
            parent = path.parent
            if parent == path:
                return None
            path = parent
        free = shutil.disk_usage(path).free
    except Exception:
        return None
    if free >= _LOW_DISK_BYTES:
        return None
    free_gb = free / 1024**3
    return (
        f"Only {free_gb:.1f} GB free on the disk that holds the worktrees; "
        "`snodo worktree list` shows old worktrees that can be removed."
    )


def checkout_warnings(project_root: Path | str, base_branch: str | None) -> list[str]:
    """Return warning lines for the checkout a queue run is about to use.

    A dirty checkout with changes to tracked files, or a branch other than the
    resolved base, gets a warning; untracked files do not count as dirty.
    Detached heads and repositories that cannot be inspected stay silent. A
    disk that holds the worktrees with less than 10 GB free also gets a warning.
    """
    from snodo.tools.git import open_repo

    warnings: list[str] = []
    try:
        with open_repo(str(project_root)) as repo:
            try:
                dirty = repo.is_dirty(untracked_files=False)
            except Exception:
                dirty = False
            if dirty:
                warnings.append(
                    "Working tree has uncommitted changes to tracked files; "
                    "commit or stash them before the run."
                )
            branch_warning = None
            try:
                if not repo.head.is_detached and base_branch:
                    current = repo.head.reference.name
                    if _FULL_SHA.fullmatch(base_branch):
                        same = repo.head.commit.hexsha == base_branch
                    else:
                        same = current == base_branch
                    if not same:
                        branch_warning = (
                            f"Checked-out branch {current!r} differs from base branch "
                            f"{base_branch!r}; the run will continue from that base."
                        )
            except Exception:
                branch_warning = None
            if branch_warning:
                warnings.append(branch_warning)
    except Exception:
        warnings = []
    disk_warning = _disk_space_warning(project_root)
    if disk_warning:
        warnings.append(disk_warning)
    return warnings
