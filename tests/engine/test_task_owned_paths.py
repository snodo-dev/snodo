from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from snodo.engine.task_owned_paths import task_owned_paths


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("Files that may change (create the new ones): a.py, b.md.", {"a.py", "b.md"}),
        (
            "\nFiles that may change: `a.py` `dir\\b.md` (create the new ones).",
            {"a.py", "dir/b.md"},
        ),
        (
            "Files that may change: `a space.py`, nested/file.py.",
            {"a space.py", "nested/file.py"},
        ),
        ("No paths here\nFiles that may change: a.py", set()),
        ("Files that may change: ../outside, /absolute, C:\\outside", set()),
    ],
)
def test_spec_paths(spec: str, expected: set[str], tmp_path: Path) -> None:
    assert task_owned_paths(spec, tmp_path / "missing", "HEAD") == expected


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_worktree_paths(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "modified").write_text("before")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "committed").write_text("committed")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "task")
    (tmp_path / "modified").write_text("after")
    (tmp_path / "untracked").write_text("new")
    assert task_owned_paths("Files that may change: spec.py", tmp_path, base) == {
        "spec.py",
        "committed",
        "modified",
        "untracked",
    }
    assert task_owned_paths("no line", tmp_path, "unknown-ref") == set()
    assert task_owned_paths(
        "Files that may change: spec.py", tmp_path, "unknown-ref"
    ) == {"spec.py"}


def test_unreadable_worktree_and_empty_result(tmp_path: Path) -> None:
    assert task_owned_paths("no line", tmp_path / "missing", "HEAD") == set()
    assert task_owned_paths(
        "Files that may change: a.py", tmp_path / "missing", "HEAD"
    ) == {"a.py"}


def test_base_branch_commit_after_worktree_creation_is_not_owned(
    tmp_path: Path,
) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "base.txt").write_text("base")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    worktree = tmp_path / "worktree"
    git(tmp_path, "worktree", "add", "-qb", "task", str(worktree))
    base_branch = git(tmp_path, "branch", "--show-current")
    (worktree / "owned.txt").write_text("owned")
    (tmp_path / "operator.txt").write_text("operator")
    git(tmp_path, "add", "operator.txt")
    git(tmp_path, "commit", "-qm", "operator commit")
    assert task_owned_paths("no line", worktree, base_branch) == {"owned.txt"}
    assert task_owned_paths("no line", worktree, "HEAD") == {"owned.txt"}
