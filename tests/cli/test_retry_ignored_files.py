"""Repeated attempts report git-ignored files left in their workspace."""

from pathlib import Path

import pytest
from git import Repo

from snodo.cli.commands.retry_workspace import setup_attempt
from snodo.infrastructure import worktree


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    with Repo.init(root, initial_branch="main") as repo:
        with repo.config_writer() as config:
            config.set_value("user", "name", "Test")
            config.set_value("user", "email", "test@example.org")
        (root / ".gitignore").write_text(
            "leftover/\n"
            "leftover-*/\n"
            "*.tmp\n"
            ".venv/\n"
            ".pytest_cache/\n"
            "__pycache__/\n"
            "node_modules/\n"
        )
        (root / "base.txt").write_text("base\n")
        repo.index.add([".gitignore", "base.txt"])
        repo.index.commit("base")
    monkeypatch.setattr(worktree, "_prepare_task_environment", lambda *a: None)
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    monkeypatch.delenv("SNODO_BENCHMARK", raising=False)
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    return str(root)


def _notice_lines(output):
    return [line for line in output.splitlines() if "git-ignored" in line]


def test_leftover_ignored_folder_is_named(project, capsys):
    path = setup_attempt(project, "task_abc", "implement feature")
    leftover = Path(path) / "leftover"
    leftover.mkdir()
    (leftover / "placeholder.txt").write_text("stale")

    capsys.readouterr()
    repeated = setup_attempt(project, "task_abc", "implement feature")
    out = capsys.readouterr().out

    assert repeated == path
    lines = _notice_lines(out)
    assert len(lines) == 1
    assert "leftover/" in lines[0]
    assert "fresh workspace has none of them" in lines[0].lower()
    assert (leftover / "placeholder.txt").read_text() == "stale"


def test_more_than_five_ignored_folders_counts_the_rest(project, capsys):
    path = setup_attempt(project, "task_abc", "implement feature")
    for number in range(1, 8):
        folder = Path(path) / f"leftover-{number}"
        folder.mkdir()
        (folder / "placeholder.txt").write_text("stale")

    capsys.readouterr()
    setup_attempt(project, "task_abc", "implement feature")
    out = capsys.readouterr().out

    lines = _notice_lines(out)
    assert len(lines) == 1
    notice = lines[0]
    for number in range(1, 6):
        assert f"leftover-{number}/" in notice
    assert "leftover-6/" not in notice
    assert "leftover-7/" not in notice
    assert "2 more" in notice


def test_only_virtual_environment_and_cache_prints_no_notice(project, capsys):
    path = setup_attempt(project, "task_abc", "implement feature")
    (Path(path) / ".venv" / "bin").mkdir(parents=True)
    (Path(path) / ".venv" / "bin" / "python").write_text("")
    (Path(path) / ".pytest_cache" / "v" / "cache").mkdir(parents=True)
    (Path(path) / ".pytest_cache" / "v" / "cache" / "nodeids").write_text("")
    (Path(path) / "node_modules" / "pkg").mkdir(parents=True)
    (Path(path) / "node_modules" / "pkg" / "index.js").write_text("")

    capsys.readouterr()
    repeated = setup_attempt(project, "task_abc", "implement feature")
    out = capsys.readouterr().out

    assert repeated == path
    assert _notice_lines(out) == []
    assert out == ""


def test_new_workspace_prints_no_ignored_notice(project, capsys):
    root_leftover = Path(project) / "leftover"
    root_leftover.mkdir()
    (root_leftover / "placeholder.txt").write_text("stale in project root")

    capsys.readouterr()
    path = setup_attempt(project, "task_abc", "implement feature")
    out = capsys.readouterr().out

    assert Path(path).exists()
    assert _notice_lines(out) == []


def test_git_failure_prints_no_notice_and_attempt_continues(
    project, capsys, monkeypatch,
):
    path = setup_attempt(project, "task_abc", "implement feature")
    leftover = Path(path) / "leftover"
    leftover.mkdir()
    (leftover / "placeholder.txt").write_text("stale")

    from git.cmd import Git

    real_execute = Git.execute

    def failing_execute(self, command, *args, **kwargs):
        parts = command.split() if isinstance(command, str) else list(command)
        if "status" in parts:
            raise RuntimeError("git status failed")
        return real_execute(self, command, *args, **kwargs)

    monkeypatch.setattr(Git, "execute", failing_execute)

    capsys.readouterr()
    repeated = setup_attempt(project, "task_abc", "implement feature")
    out = capsys.readouterr().out

    assert repeated == path
    assert _notice_lines(out) == []
    assert (leftover / "placeholder.txt").read_text() == "stale"
