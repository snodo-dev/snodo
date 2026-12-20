"""Tests for the queue run checkout preflight warnings."""

import subprocess

from snodo.cli.commands.queue_preflight import checkout_warnings


def _git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True,
    )


def _repo(tmp_path, branch="main"):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", branch)
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-m", "initial")
    return root


def test_clean_tree_on_base_branch_has_no_warnings(tmp_path):
    root = _repo(tmp_path)
    assert checkout_warnings(root, "main") == []


def test_dirty_tracked_file_warns(tmp_path):
    root = _repo(tmp_path)
    (root / "README.md").write_text("changed\n")
    warnings = checkout_warnings(root, "main")
    assert len(warnings) == 1
    assert "uncommitted changes to tracked files" in warnings[0]


def test_different_branch_warns(tmp_path):
    root = _repo(tmp_path, branch="release")
    warnings = checkout_warnings(root, "main")
    assert len(warnings) == 1
    assert "'release'" in warnings[0]
    assert "'main'" in warnings[0]
    assert "differs from base branch" in warnings[0]


def test_base_equal_to_current_branch_has_no_branch_warning(tmp_path):
    root = _repo(tmp_path, branch="release")
    warnings = checkout_warnings(root, "release")
    assert warnings == []


def test_untracked_only_is_not_dirty(tmp_path):
    root = _repo(tmp_path)
    (root / "scratch.txt").write_text("untracked\n")
    assert checkout_warnings(root, "main") == []


def test_detached_head_has_no_warning_or_error(tmp_path):
    root = _repo(tmp_path)
    _git(root, "checkout", "--detach", "HEAD")
    assert checkout_warnings(root, "main") == []


def test_missing_repository_has_no_warning_or_error(tmp_path):
    root = tmp_path / "not-a-repo"
    root.mkdir()
    assert checkout_warnings(root, "main") == []
