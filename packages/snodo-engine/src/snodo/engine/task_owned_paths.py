"""Read task ownership from the leading spec line and its isolated worktree."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path, PurePosixPath


_SPEC_LINE = re.compile(
    r"^\s*Files that may change(?:\s*\([^)]*\))?\s*:\s*(.*)$", re.IGNORECASE
)


def _spec_paths(spec: str) -> set[str]:
    """Parse the first nonblank line: a comma/space-separated list of paths.

    The label may have a parenthetical, as may the end of the list. Backticks
    quote paths, including paths containing spaces. This prose format is a
    best-effort contract, not a structured task manifest.
    """
    line = next((line for line in spec.splitlines() if line.strip()), "")
    match = _SPEC_LINE.match(line)
    if not match:
        return set()
    value = re.sub(r"\s*\([^)]*\)\s*\.?\s*$", "", match.group(1))
    paths = set()
    for token in re.findall(r"`([^`]+)`|([^,\s`]+)", value):
        path = (token[0] or token[1].rstrip(".")).replace("\\", "/")
        pure = PurePosixPath(path)
        if (
            path
            and not pure.is_absolute()
            and ".." not in pure.parts
            and not re.match(r"^[A-Za-z]:", path)
        ):
            paths.add(str(pure))
    return paths


def _worktree_paths(worktree: str | Path, base_ref: str) -> set[str]:
    """Return Git changes only when both the worktree and base are readable."""
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}

    def git(*args: str, cwd: str | Path = worktree) -> bytes:
        return subprocess.run(  # noqa: S603 - fixed Git command, no shell
            ["git", *args],  # noqa: S607 - Git is resolved from PATH
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        ).stdout

    root = os.fsdecode(git("rev-parse", "--show-toplevel")).strip()
    base = os.fsdecode(
        git(
            "rev-parse",
            "--verify",
            "--end-of-options",
            f"{base_ref}^{{commit}}",
            cwd=root,
        )
    ).strip()
    try:
        merge_base = os.fsdecode(git("merge-base", base, "HEAD", cwd=root)).strip()
    except Exception:
        merge_base = ""
    start = merge_base or base
    changed = git(
        "diff",
        "--no-ext-diff",
        "--no-renames",
        "--name-only",
        "-z",
        start,
        "--",
        cwd=root,
    )
    untracked = git("ls-files", "--others", "--exclude-standard", "-z", cwd=root)
    return {os.fsdecode(path) for path in (changed + untracked).split(b"\0") if path}


def task_owned_paths(spec: str, worktree: str | Path, base_ref: str) -> set[str]:
    """Return owned repo-relative paths; unavailable sources contribute nothing."""
    try:
        paths = _spec_paths(spec)
    except Exception:
        paths = set()
    try:
        paths.update(_worktree_paths(worktree, base_ref))
    except Exception:
        return paths
    return paths
