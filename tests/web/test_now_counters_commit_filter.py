"""Commit-window filtering for the local Now counters."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import time

from snodo.web.now_counters import project_now_counters


NOW = 1_700_000_000


def _git(path: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True, env=env).strip()


def _repo(path: Path) -> None:
    path.mkdir()
    (path / ".snodo").mkdir()
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")


def _commit(path: Path, message: str, timestamp: int | None = None) -> None:
    env = os.environ.copy()
    if timestamp is not None:
        date = f"@{timestamp} +0000"
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    _git(path, "commit", "--allow-empty", "-m", message, env=env)


def test_small_cutoff_counts_commit_after_a_boundary_passes(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    _commit(project, "fresh")
    time.sleep(1.1)

    result = project_now_counters(project, 1000)

    assert result["commits"] == 1


def test_real_cutoff_uses_date_filter_and_excludes_old_commit(
    tmp_path: Path, monkeypatch
) -> None:
    project = tmp_path / "project"
    _repo(project)
    _commit(project, "old", NOW - 3 * 86400)
    _commit(project, "fresh", NOW - 60)

    calls: list[dict[str, object]] = []
    from snodo.web import now_counters

    original_open_repo = now_counters.open_repo

    class RecordingRepo:
        def __init__(self, repo):
            self._repo = repo

        def iter_commits(self, *args: str, **kwargs: str):
            calls.append({"args": args, "kwargs": kwargs})
            return self._repo.iter_commits(*args, **kwargs)

    monkeypatch.setattr(
        now_counters,
        "open_repo",
        lambda root: RecordingRepo(original_open_repo(root)),
    )

    result = project_now_counters(project, NOW)

    assert result["commits"] == 1
    assert calls == [{"args": ("--all",), "kwargs": {"since_as_filter": f"@{NOW - 86400}"}}]
