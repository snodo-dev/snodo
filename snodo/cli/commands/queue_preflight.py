"""Read-only checkout checks run before a queue starts."""

from __future__ import annotations

import re
from pathlib import Path

_FULL_SHA = re.compile(r"[0-9a-fA-F]{40}")


def checkout_warnings(project_root: Path | str, base_branch: str | None) -> list[str]:
    """Return warning lines for the checkout a queue run is about to use.

    A dirty checkout with changes to tracked files, or a branch other than the
    resolved base, gets a warning; untracked files do not count as dirty.
    Detached heads and repositories that cannot be inspected stay silent.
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
        return []
    return warnings
