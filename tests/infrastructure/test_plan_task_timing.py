"""Tests for the infrastructure read-only task timing reader."""

import json
from datetime import datetime, timezone

from snodo.infrastructure.plan_task_timing import read_task_runs


def test_reads_current_and_attempts_oldest_first(tmp_path):
    task = tmp_path / ".snodo" / "tasks" / "changelog"
    attempts = task / "attempts"
    attempts.mkdir(parents=True)
    (task / "state.json").write_text(json.dumps({
        "started_at": 30, "status": "running", "job_id": "third",
    }))
    (attempts / "2.json").write_text(json.dumps({
        "started_at": 20, "completed_at": "2024-01-01T00:00:00Z",
        "status": "halted", "halt": {"status": "blocked"}, "job_id": "second",
    }))
    (attempts / "1.json").write_text(json.dumps({
        "started_at": 10, "completed_at": 15, "status": "done", "job_id": "first",
    }))
    (attempts / "broken.json").write_text("{invalid")
    (attempts / "not-an-object.json").write_text("[]")

    assert read_task_runs(tmp_path, "changelog") == [
        {"started_at": 10, "completed_at": 15, "status": "done", "halt_status": None, "source": "attempt"},
        {"started_at": 20, "completed_at": datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp(),
         "status": "halted", "halt_status": "blocked", "source": "attempt"},
        {"started_at": 30, "completed_at": None, "status": "running", "halt_status": None, "source": "current"},
    ]


def test_unsafe_and_missing_tasks(tmp_path):
    for task_id in ("../other", "..", ".", "a/b", "a\\b", "", "a..b"):
        assert read_task_runs(tmp_path, task_id) == []
    assert read_task_runs(tmp_path, "missing") == []


def test_does_not_follow_symlinks_outside_task(tmp_path):
    task = tmp_path / ".snodo" / "tasks" / "safe"
    attempts = task / "attempts"
    attempts.mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text('{"started_at": 1}')
    (task / "state.json").symlink_to(outside)
    (attempts / "1.json").symlink_to(outside)
    assert read_task_runs(tmp_path, "safe") == []
