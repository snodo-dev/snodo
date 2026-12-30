"""Tests for finding the main checkout from a checkout or worktree."""

import os
import subprocess

from snodo.infrastructure.main_checkout import main_checkout_root


def _repo(root):
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=root, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=root, check=True)
    return root


def _worktree(main, target):
    subprocess.run(
        ["git", "worktree", "add", "-q", "--detach", str(target)],
        cwd=main,
        check=True,
    )
    return target


def test_main_checkout_returns_itself(tmp_path):
    main = _repo(tmp_path / "main")
    assert main_checkout_root(main) == main.resolve()


def test_worktree_outside_main_returns_main(tmp_path):
    main = _repo(tmp_path / "main")
    worktree = _worktree(main, tmp_path / "elsewhere" / "task")
    assert main_checkout_root(worktree) == main.resolve()


def test_relative_gitdir_line_returns_main(tmp_path):
    main = _repo(tmp_path / "main")
    worktree = _worktree(main, tmp_path / "task")
    marker = (worktree / ".git").read_text(encoding="utf-8").strip()
    git_dir = marker.partition(":")[2].strip()
    relative = os.path.relpath(git_dir, worktree)
    (worktree / ".git").write_text(f"gitdir: {relative}\n", encoding="utf-8")
    assert main_checkout_root(worktree) == main.resolve()


def test_folder_without_git_returns_resolved_folder(tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    assert main_checkout_root(folder) == folder.resolve()


def test_broken_git_file_returns_resolved_folder(tmp_path):
    folder = tmp_path / "broken"
    folder.mkdir()
    (folder / ".git").write_text("not a gitdir\n", encoding="utf-8")
    assert main_checkout_root(folder) == folder.resolve()


def test_bare_repository_returns_resolved_folder(tmp_path):
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    assert main_checkout_root(bare) == bare.resolve()


def test_common_git_directory_not_named_git_returns_resolved_folder(tmp_path):
    folder = tmp_path / "separate"
    folder.mkdir()
    git_dir = tmp_path / "store" / "elsewhere"
    git_dir.mkdir(parents=True)
    (folder / ".git").write_text(f"gitdir: {git_dir}\n", encoding="utf-8")
    (git_dir / "commondir").write_text(".", encoding="utf-8")
    assert main_checkout_root(folder) == folder.resolve()
