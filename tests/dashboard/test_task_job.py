import json
from datetime import datetime, timezone

from snodo.dashboard.task_job import resolve_task_job


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_plain_job_reference(tmp_path):
    assert resolve_task_job(tmp_path, "p", "t", [{"task_ref": "p:t", "job_id": "j_plain"}]) == "j_plain"


def test_usage_record_match(tmp_path):
    write(tmp_path / ".snodo/jobs/j_usage/state.json", {"usage": [{"task_id": "t"}]})
    assert resolve_task_job(tmp_path, "p", "t", []) == "j_usage"


def test_queue_window_match(tmp_path):
    root = tmp_path / ".snodo"
    write(root / "tasks/t/state.json", {"started_at": "2026-01-01T00:05:00Z"})
    write(root / "jobs/j_queue/task.json", {"queue_run": True})
    write(root / "jobs/j_queue/state.json", {"started_at": "2026-01-01T00:00:00Z", "completed_at": "2026-01-01T00:10:00Z"})
    assert resolve_task_job(tmp_path, "p", "t", [], now=datetime(2026, 1, 1, tzinfo=timezone.utc)) == "j_queue"
