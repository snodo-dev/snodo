"""Tests for local Now counters."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

from snodo.infrastructure import job_summary
from snodo.web.now_counters import UNAVAILABLE, project_now_counters


NOW = 1_700_000_000


@pytest.fixture(autouse=True)
def _clear_job_summary_cache():
    job_summary._cache.clear()
    yield
    job_summary._cache.clear()


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _git(path: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.check_output(["git", "-C", str(path), *args], text=True, env=env).strip()


def _repo(path: Path) -> None:
    path.mkdir()
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test")
    (path / "tracked.txt").write_text("base", encoding="utf-8")
    _git(path, "add", "tracked.txt")
    _commit(path, "base", NOW - 3 * 86400)


def _commit(path: Path, message: str, timestamp: int) -> None:
    env = os.environ.copy()
    date = f"@{timestamp} +0000"
    env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    _git(path, "commit", "--allow-empty", "-m", message, env=env)


def _plan(path: Path, name: str, tasks: dict[str, object], waves: list[dict]) -> Path:
    plan = path / ".snodo" / "plans" / name
    _write_json(plan / "status.json", {"tasks": tasks})
    wave_lines = "".join(
        f"  - id: {wave['id']}\n    tasks: [{', '.join(wave['tasks'])}]\n" for wave in waves
    )
    (plan / "plan.yml").write_text("intent: test\nwaves:\n" + wave_lines, encoding="utf-8")
    return plan


def _job(path: Path, job_id: str, task_id: str, status: str, timestamp: int,
         plan: str | None = None, *, created_at: int | None = None,
         task_plan: str | None = None, queues: str | None = None,
         job_type: str | None = None) -> None:
    job = path / ".snodo" / "jobs" / job_id
    task = {"task_id": task_id}
    if plan is not None:
        task["plan_name"] = plan
    if task_plan is not None:
        task["task_plan"] = task_plan
    if queues is not None:
        task["queue_run"] = True
        task["queues"] = queues
    _write_json(job / "task.json", task)
    state = {"status": status, "started_at": timestamp}
    if created_at is not None:
        state["created_at"] = created_at
    if job_type is not None:
        state["job_type"] = job_type
    _write_json(job / "state.json", state)


def _snapshot(root: Path) -> dict[str, tuple[str, int]]:
    return {
        str(path.relative_to(root)): (path.read_bytes().hex(), path.stat().st_mtime_ns)
        for path in root.rglob("*") if path.is_file()
    }


def test_counts_recent_plan_tasks_waves_outside_tasks_and_commits_read_only(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    _plan(project, "recent", {"task-a": "completed", "task-b": "blocked"}, [
        {"id": "one", "tasks": ["task-a"]}, {"id": "two", "tasks": ["task-b"]},
    ])
    old = _plan(project, "old", {"old-task": "in_progress"}, [{"id": "old-wave", "tasks": ["old-task"]}])
    os.utime(old / "status.json", (NOW - 2 * 86400, NOW - 2 * 86400))
    _write_json(project / ".snodo" / "queues.json", {"recent": "queue-a", "old": "queue-b"})
    _job(project, "recent-job", "task-a", "completed", NOW - 60, "recent")
    _job(project, "outside-job", "standalone", "running", NOW - 30)
    _commit(project, "recent commit", NOW - 60)
    _commit(project, "old commit", NOW - 2 * 86400)
    before = _snapshot(project)

    result = project_now_counters(project, NOW)

    assert result["active"] is True
    assert result["plans_queues"] == {"plans": 1, "queues": 1}
    assert result["waves"] == 2
    assert result["tasks"] == {"total": 3, "by_status": {"completed": 1, "blocked": 1, "running": 1}}
    assert result["commits"] == 1
    assert result["recons"] == {"count": 0, "running": 0, "completed": 0}
    assert _snapshot(project) == before


def test_missing_project_is_unavailable(tmp_path: Path) -> None:
    result = project_now_counters(tmp_path / "missing", NOW)
    assert all(value == UNAVAILABLE for value in result.values())


def test_missing_project_has_unavailable_figures(tmp_path: Path) -> None:
    result = project_now_counters(tmp_path / "missing", NOW)
    assert all(value == UNAVAILABLE for value in result.values())


def test_unreadable_project_returns_unavailable(tmp_path: Path, monkeypatch) -> None:
    project = tmp_path / "project"
    _repo(project)
    (project / ".snodo" / "plans").mkdir(parents=True)
    original_iterdir = Path.iterdir

    def unreadable(path: Path):
        if path == project / ".snodo" / "plans":
            raise PermissionError("permission denied")
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", unreadable)
    result = project_now_counters(project, NOW)

    assert all(value == UNAVAILABLE for value in result.values())


def test_recon_counters_use_started_and_completed_window_and_effective_state(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    recons = project / ".snodo" / "recons"
    for name, state in {
        "running": {"status": "running", "created_at": NOW - 60},
        "recent-done": {"status": "complete", "created_at": NOW - 7200, "completed_at": NOW - 30},
        "old-done": {"status": "complete", "created_at": NOW - 3 * 86400, "completed_at": NOW - 2 * 86400},
        "stale": {"status": "running", "created_at": NOW - 7200},
    }.items():
        _write_json(recons / name / "state.json", state)

    result = project_now_counters(project, NOW)

    assert result["recons"] == {"count": 3, "running": 1, "completed": 1}


def test_job_records_are_not_read_again_on_second_count(tmp_path: Path, monkeypatch) -> None:
    project = tmp_path / "project"
    _repo(project)
    jobs_dir = project / ".snodo" / "jobs"
    for index in range(24):
        _job(project, f"old-job-{index}", f"old-task-{index}", "completed",
             NOW - 3 * 86400, f"plan-{index % 3}")
    for index in range(3):
        plan = _plan(project, f"plan-{index}", {f"old-task-{index}": "completed"}, [])
        os.utime(plan / "status.json", (NOW - 3 * 86400, NOW - 3 * 86400))

    opened: list[Path] = []
    original_open = open

    def counting_open(file, *args, **kwargs):
        if isinstance(file, (str, os.PathLike)):
            path = Path(os.fspath(file))
            if jobs_dir in path.parents and path.name in {"state.json", "task.json"}:
                opened.append(path)
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", counting_open)

    project_now_counters(project, NOW)
    assert len(opened) == 2 * 24
    assert len(set(opened)) == len(opened)

    opened.clear()
    for index in range(3, 12):
        plan = _plan(project, f"plan-{index}", {}, [])
        os.utime(plan / "status.json", (NOW - 3 * 86400, NOW - 3 * 86400))
    project_now_counters(project, NOW)
    assert opened == []


def test_commit_counter_counts_window_boundary_and_future_dates(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    (project / ".snodo").mkdir()
    _commit(project, "at cutoff", NOW - 86400)
    _commit(project, "future", NOW + 3600)
    _commit(project, "old after recent", NOW - 2 * 86400)
    _commit(project, "recent", NOW - 60)

    result = project_now_counters(project, NOW)

    assert result["commits"] == 3


def test_commit_counter_is_zero_without_commits_in_window(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    (project / ".snodo").mkdir()

    result = project_now_counters(project, NOW)

    assert result["commits"] == 0
    assert result["active"] is False


def test_commit_counter_reports_unavailable_when_git_cannot_be_read(
    tmp_path: Path, monkeypatch
) -> None:
    project = tmp_path / "project"
    _repo(project)
    (project / ".snodo").mkdir()

    def fail(_path: str):
        raise OSError("git unavailable")

    monkeypatch.setattr("snodo.web.now_counters.open_repo", fail)
    result = project_now_counters(project, NOW)

    assert result["commits"] == UNAVAILABLE


def test_superseded_failed_outside_job_is_excluded_and_counted_separately(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    _plan(project, "recent", {}, [])
    _job(project, "old-failed", "task-1", "failed", NOW - 120, task_plan="plan-a",
         created_at=NOW - 120)
    _job(project, "new-completed", "task-1", "completed", NOW - 30, task_plan="plan-a",
         created_at=NOW - 30)

    result = project_now_counters(project, NOW)

    assert result["tasks"]["by_status"] == {"completed": 1}
    assert result["tasks"]["superseded"] == 1


def test_newest_failed_outside_job_still_counts_as_failed(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    _plan(project, "recent", {}, [])
    _job(project, "old-failed", "task-1", "failed", NOW - 120, task_plan="plan-a",
         created_at=NOW - 120)
    _job(project, "new-failed", "task-1", "failed", NOW - 30, task_plan="plan-a",
         created_at=NOW - 30)

    result = project_now_counters(project, NOW)

    assert result["tasks"]["by_status"] == {"failed": 1}
    assert result["tasks"]["superseded"] == 1


def test_queue_run_rows_are_superseded_by_queues_value_in_counters(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    _plan(project, "recent", {}, [])
    _job(project, "queue-old", "queue-old", "failed", NOW - 120,
         queues="default", job_type="queue", created_at=NOW - 120)
    _job(project, "queue-new", "queue-new", "completed", NOW - 30,
         queues="default", job_type="queue", created_at=NOW - 30)

    result = project_now_counters(project, NOW)

    assert result["tasks"]["by_status"] == {"completed": 1}
    assert result["tasks"]["superseded"] == 1


def test_project_without_jobs_keeps_unchanged_task_counters(tmp_path: Path) -> None:
    project = tmp_path / "project"
    _repo(project)
    _plan(project, "recent", {"task-a": "completed"}, [{"id": "one", "tasks": ["task-a"]}])

    result = project_now_counters(project, NOW)

    assert result["tasks"] == {"total": 1, "by_status": {"completed": 1}}


def test_supersession_rule_failure_keeps_counters_working(tmp_path: Path, monkeypatch) -> None:
    project = tmp_path / "project"
    _repo(project)
    _plan(project, "recent", {}, [])
    _job(project, "queue-old", "queue-old", "failed", NOW - 120,
         queues="default", job_type="queue", created_at=NOW - 120)
    _job(project, "queue-new", "queue-new", "completed", NOW - 30,
         queues="default", job_type="queue", created_at=NOW - 30)

    def fail(_jobs):
        raise RuntimeError("rule unavailable")

    monkeypatch.setattr("snodo.web.now_counters.superseded_job_ids", fail)
    result = project_now_counters(project, NOW)

    assert result["tasks"]["by_status"] == {"failed": 1, "completed": 1}
    assert "superseded" not in result["tasks"]
