"""Locate the main checkout that owns a repository or worktree.

A task runs in its own git worktree, but the project's ``.snodo`` directory
lives in the main checkout and git does not copy ignored files into a
worktree. This module finds the main checkout by reading the ``.git`` marker
and the common git directory, without starting a git process.
"""

from __future__ import annotations

from pathlib import Path


def main_checkout_root(path: str | Path) -> Path:
    """Return the main checkout root for *path*, resolved.

    For the main checkout itself this is the same folder. For a linked
    worktree it is the checkout the worktree belongs to. Folders without git,
    broken ``.git`` files, bare repositories, and common git directories not
    named ``.git`` return *path* resolved; this never raises.
    """
    root = Path(path).resolve()
    try:
        git_entry = root / ".git"
        if git_entry.is_dir():
            return root
        if not git_entry.is_file():
            return root

        marker = git_entry.read_text(encoding="utf-8").strip()
        if not marker.startswith("gitdir:"):
            return root
        git_dir = Path(marker.partition(":")[2].strip())
        if not git_dir.is_absolute():
            git_dir = root / git_dir
        git_dir = git_dir.resolve()

        common_dir_file = git_dir / "commondir"
        if not common_dir_file.is_file():
            return root
        common_dir = Path(common_dir_file.read_text(encoding="utf-8").strip())
        if not common_dir.is_absolute():
            common_dir = git_dir / common_dir
        common_dir = common_dir.resolve()
        if common_dir.name != ".git":
            return root
        return common_dir.parent
    except Exception:
        return root
