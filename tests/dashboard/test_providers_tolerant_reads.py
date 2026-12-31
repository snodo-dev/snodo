"""Regression tests for independently read dashboard state files."""

import json
import logging

from snodo.dashboard.providers import DashboardDataProvider


def _job(root, name, created):
    path = root / ".snodo" / "jobs" / name
    path.mkdir(parents=True)
    (path / "task.json").write_text(json.dumps({"task_id": f"plan:{name}"}))
    (path / "state.json").write_text(json.dumps({
        "status": "done", "created_at": created, "started_at": 1,
        "completed_at": 3, "exit_code": 0,
    }))
    return path


def test_invalid_middle_job_does_not_hide_other_jobs(tmp_path):
    _job(tmp_path, "first", 2)
    bad = _job(tmp_path, "middle", 3)
    _job(tmp_path, "last", 1)
    (bad / "state.json").write_text('{"status":')
    jobs = DashboardDataProvider(str(tmp_path)).get_jobs("")
    assert jobs == [
        {"job_id": name, "task_ref": f"plan:{name}", "status": "done",
         "duration": 2, "created_at": created, "started_at": 1,
         "completed_at": 3, "exit_code": 0, "job_type": "task",
         "plan": "", "queues": None, "halt_type": None}
        for name, created in [("last", 1), ("first", 2)]
    ]


def test_non_object_task_is_skipped(tmp_path):
    _job(tmp_path, "first", 1)
    bad = _job(tmp_path, "middle", 2)
    _job(tmp_path, "last", 3)
    (bad / "task.json").write_text("[]")
    assert [j["job_id"] for j in DashboardDataProvider(str(tmp_path)).get_jobs("")] == [
        "first", "last",
    ]


def test_warning_once_per_path_until_recovery(tmp_path, caplog):
    path = _job(tmp_path, "bad", 1) / "state.json"
    path.write_text("{")
    provider = DashboardDataProvider(str(tmp_path))
    with caplog.at_level(logging.DEBUG, logger="snodo.dashboard.providers"):
        provider.get_jobs("")
        # The suppression is shared by provider instances.
        DashboardDataProvider(str(tmp_path)).get_jobs("")
        records = [r for r in caplog.records if str(path) in r.getMessage()]
        assert [r.levelno for r in records] == [logging.WARNING, logging.DEBUG]
        path.write_text("{}")
        provider.get_jobs("")
        path.write_text("{")
        provider.get_jobs("")
        assert [r.levelno for r in caplog.records if str(path) in r.getMessage()] == [
            logging.WARNING, logging.DEBUG, logging.WARNING,
        ]


def test_invalid_plan_does_not_hide_other_tasks(tmp_path):
    plans = tmp_path / ".snodo" / "plans"
    bad = plans / "bad"
    good = plans / "good"
    bad.mkdir(parents=True)
    good.mkdir()
    (bad / "status.json").write_text("{")
    (good / "status.json").write_text(json.dumps({"tasks": {
        "a": "done", "b": {"status": "running", "parent_task_ref": "good:a", "depth": 1},
    }}))
    assert DashboardDataProvider(str(tmp_path)).get_tasks("") == [
        {"plan_name": "good", "task_id": "a", "task_ref": "good:a", "status": "done",
         "parent_task_ref": None, "depth": 0},
        {"plan_name": "good", "task_id": "b", "task_ref": "good:b", "status": "running",
         "parent_task_ref": "good:a", "depth": 1},
    ]
