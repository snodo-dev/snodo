"""Job listings reuse cached summaries and keep the existing entries."""

from __future__ import annotations

import builtins
import json
import logging
import os
from pathlib import Path

import pytest

from snodo.dashboard import providers
from snodo.dashboard.providers import DashboardDataProvider
from snodo.infrastructure import job_summary


@pytest.fixture(autouse=True)
def _clear_job_caches():
    job_summary._cache.clear()
    providers._job_failures.clear()
    providers._failed_state_paths.clear()
    yield
    job_summary._cache.clear()
    providers._job_failures.clear()
    providers._failed_state_paths.clear()


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _job(
    root: Path,
    job_id: str,
    task: dict,
    state: dict,
) -> Path:
    directory = root / ".snodo" / "jobs" / job_id
    _write_json(directory / "task.json", task)
    _write_json(directory / "state.json", state)
    return directory


def _count_job_opens(monkeypatch, root: Path, call):
    jobs_dir = root / ".snodo" / "jobs"
    opened: list[Path] = []
    inside = False
    original_builtin_open = builtins.open
    original_path_open = Path.open

    def is_job_file(value: object) -> bool:
        try:
            path = Path(value)  # type: ignore[arg-type]
        except TypeError:
            return False
        return jobs_dir in path.parents and path.name in {"task.json", "state.json"}

    def wrapper(original):
        def counted(file, *args, **kwargs):
            nonlocal inside
            record = not inside and is_job_file(file)
            if record:
                opened.append(Path(file))
                inside = True
            try:
                return original(file, *args, **kwargs)
            finally:
                if record:
                    inside = False
        return counted

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", wrapper(original_builtin_open))
        patch.setattr(Path, "open", wrapper(original_path_open))
        result = call()
    return len(opened), result


def test_listing_opens_each_job_once_then_reuses_unchanged_summaries(
    tmp_path: Path, monkeypatch,
) -> None:
    root = tmp_path / "project"
    job_ids = ["task-job", "plan-job", "queue-job", "retry-job"]
    _job(root, "task-job", {"task_id": "task-1"}, {
        "status": "completed", "created_at": 1, "started_at": 2,
        "completed_at": 3, "exit_code": 0,
    })
    _job(root, "plan-job", {"plan_name": "build"}, {
        "status": "completed", "created_at": 2, "started_at": 4,
        "completed_at": 5, "exit_code": 0,
    })
    _job(root, "queue-job", {"queue_run": True, "queues": ["default"]}, {
        "status": "completed", "created_at": 3, "started_at": 6,
        "completed_at": 8, "exit_code": 0,
    })
    _job(root, "retry-job", {"retry_task_id": "retry-1"}, {
        "status": "completed", "created_at": 4, "started_at": 9,
        "completed_at": 10, "exit_code": 1,
    })
    provider = DashboardDataProvider(str(root))

    first_opens, first = _count_job_opens(monkeypatch, root, lambda: provider.get_jobs(""))
    assert first_opens == 2 * len(job_ids)
    assert [job["job_id"] for job in first] == job_ids

    second_opens, second = _count_job_opens(monkeypatch, root, lambda: provider.get_jobs(""))
    assert second_opens == 0
    assert second == first

    changed = root / ".snodo" / "jobs" / "plan-job" / "state.json"
    _write_json(changed, {
        "status": "failed", "created_at": 2, "started_at": 4,
        "completed_at": 6, "exit_code": 1,
    })
    stat = changed.stat()
    os.utime(changed, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    changed_opens, changed_rows = _count_job_opens(
        monkeypatch, root, lambda: provider.get_jobs("")
    )
    assert changed_opens == 2
    rows = {job["job_id"]: job for job in changed_rows}
    assert rows["plan-job"]["status"] == "failed"
    assert rows["plan-job"]["duration"] == 2


def test_entries_keep_today_values_and_add_job_identity_fields(
    tmp_path: Path, monkeypatch, caplog,
) -> None:
    monkeypatch.setattr("time.time", lambda: 1000.0)
    root = tmp_path / "project"
    _job(root, "task-job", {"task_id": "task-a"}, {
        "status": "completed", "created_at": 1, "started_at": 10,
        "completed_at": 13, "exit_code": 0,
    })
    _job(root, "plan-job", {"plan_name": "build"}, {
        "status": "blocked", "created_at": 2, "started_at": 20,
        "completed_at": 25, "exit_code": 2,
        "halt": {"halt_type": "blocked"},
    })
    _job(root, "queue-job", {
        "task_id": "q-task", "queue_run": True, "queues": ["default"],
    }, {
        "status": "completed", "created_at": 3, "started_at": 30,
        "completed_at": 31, "exit_code": 0,
    })
    _job(root, "running-job", {"task_id": "run-task"}, {
        "status": "running", "created_at": 4, "started_at": 940,
    })
    _job(root, "retry-job", {"retry_task_id": "retry-1"}, {
        "status": "completed", "created_at": 5, "started_at": 50,
        "completed_at": 55, "exit_code": 1,
    })
    broken = _job(root, "broken-job", {"task_id": "broken"}, {
        "status": "running", "created_at": 6, "started_at": 60,
    })
    broken_state = broken / "state.json"
    broken_state.write_text("{", encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="snodo.dashboard.providers"):
        jobs = DashboardDataProvider(str(root)).get_jobs("")

    assert jobs == [
        {
            "job_id": "task-job", "task_ref": "task-a", "status": "completed",
            "duration": 3, "created_at": 1, "started_at": 10,
            "completed_at": 13, "exit_code": 0, "job_type": "task",
            "plan": "", "queues": None, "halt_type": None,
        },
        {
            "job_id": "plan-job", "task_ref": "", "status": "blocked",
            "duration": 5, "created_at": 2, "started_at": 20,
            "completed_at": 25, "exit_code": 2, "job_type": "plan",
            "plan": "build", "queues": None, "halt_type": "blocked",
        },
        {
            "job_id": "queue-job", "task_ref": "q-task", "status": "completed",
            "duration": 1, "created_at": 3, "started_at": 30,
            "completed_at": 31, "exit_code": 0, "job_type": "queue",
            "plan": "", "queues": ["default"], "halt_type": None,
        },
        {
            "job_id": "running-job", "task_ref": "run-task", "status": "running",
            "duration": 60.0, "created_at": 4, "started_at": 940,
            "completed_at": None, "exit_code": None, "job_type": "task",
            "plan": "", "queues": None, "halt_type": None,
        },
        {
            "job_id": "retry-job", "task_ref": "retry-1", "status": "completed",
            "duration": 5, "created_at": 5, "started_at": 50,
            "completed_at": 55, "exit_code": 1, "job_type": "task",
            "plan": "", "queues": None, "halt_type": None,
        },
    ]
    warnings = [
        record for record in caplog.records
        if record.levelno == logging.WARNING and str(broken_state) in record.getMessage()
    ]
    assert len(warnings) == 1


def test_running_job_duration_is_worked_out_at_each_call(
    tmp_path: Path, monkeypatch,
) -> None:
    root = tmp_path / "project"
    _job(root, "running-job", {"task_id": "run-task"}, {
        "status": "running", "created_at": 1, "started_at": 940,
    })
    provider = DashboardDataProvider(str(root))

    monkeypatch.setattr("time.time", lambda: 1000.0)
    first_opens, first = _count_job_opens(monkeypatch, root, lambda: provider.get_jobs(""))
    assert first_opens == 2
    assert first[0]["duration"] == 60.0

    monkeypatch.setattr("time.time", lambda: 1010.0)
    second_opens, second = _count_job_opens(monkeypatch, root, lambda: provider.get_jobs(""))
    assert second_opens == 0
    assert second[0]["duration"] == 70.0


def test_broken_record_warns_once_and_is_not_opened_again_unchanged(
    tmp_path: Path, monkeypatch, caplog,
) -> None:
    root = tmp_path / "project"
    _job(root, "good-job", {"task_id": "good"}, {
        "status": "completed", "created_at": 1, "started_at": 2, "completed_at": 3,
    })
    broken = _job(root, "broken-job", {"task_id": "broken"}, {
        "status": "completed", "created_at": 2, "started_at": 3, "completed_at": 4,
    })
    broken_state = broken / "state.json"
    broken_state.write_text("{", encoding="utf-8")
    provider = DashboardDataProvider(str(root))

    with caplog.at_level(logging.DEBUG, logger="snodo.dashboard.providers"):
        first_opens, first = _count_job_opens(
            monkeypatch, root, lambda: provider.get_jobs("")
        )
        second_opens, second = _count_job_opens(
            monkeypatch, root, lambda: provider.get_jobs("")
        )
    assert first_opens == 4
    assert second_opens == 0
    assert [job["job_id"] for job in first] == ["good-job"]
    assert [job["job_id"] for job in second] == ["good-job"]
    records = [
        record for record in caplog.records
        if str(broken_state) in record.getMessage()
    ]
    assert [record.levelno for record in records] == [logging.WARNING, logging.DEBUG]
