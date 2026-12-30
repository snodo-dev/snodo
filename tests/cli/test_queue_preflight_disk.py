"""Tests for the queue run disk-space preflight warning."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

from snodo.cli.commands import queue_preflight
from snodo.cli.commands.queue_preflight import checkout_warnings

_GB = 1024**3


def _git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True,
    )


def _repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-m", "initial")
    return root


def _disk_usage(free):
    return lambda path: SimpleNamespace(
        total=100 * _GB, used=100 * _GB - free, free=free,
    )


def test_low_disk_space_warns_with_free_space(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    monkeypatch.setattr(
        queue_preflight.shutil, "disk_usage", _disk_usage(2.8 * _GB),
    )
    warnings = checkout_warnings(root, "main")
    assert len(warnings) == 1
    assert "2.8 GB" in warnings[0]
    assert "snodo worktree list" in warnings[0]
    assert "old worktrees" in warnings[0]


def test_enough_disk_space_has_no_warning(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    monkeypatch.setattr(
        queue_preflight.shutil, "disk_usage", _disk_usage(10 * _GB),
    )
    assert checkout_warnings(root, "main") == []


def test_unreadable_free_space_has_no_warning_or_error(tmp_path, monkeypatch):
    root = _repo(tmp_path)

    def fail(path):
        raise OSError("disk usage unavailable")

    monkeypatch.setattr(queue_preflight.shutil, "disk_usage", fail)
    assert checkout_warnings(root, "main") == []


def test_missing_worktree_folder_still_warns(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    container = tmp_path / ".snodo-worktrees"
    assert not container.exists()
    checked: list[Path] = []

    def disk_usage(path):
        checked.append(Path(path))
        return SimpleNamespace(total=100 * _GB, used=97 * _GB, free=3 * _GB)

    monkeypatch.setattr(queue_preflight.shutil, "disk_usage", disk_usage)
    warnings = checkout_warnings(root, "main")
    assert len(warnings) == 1
    assert "3.0 GB" in warnings[0]
    assert checked and checked[0].exists()
