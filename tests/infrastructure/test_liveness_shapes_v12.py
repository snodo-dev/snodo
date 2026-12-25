"""Tests for the interface 12 liveness join-key shapes."""

import pytest
from jsonschema import ValidationError, validate
from pydantic import TypeAdapter

from snodo.infrastructure.cloud_liveness import LivenessSnapshotV6
from snodo.infrastructure.liveness_shapes_v12 import LivenessSnapshotV12

CALL_KEYS = {"id", "role", "model", "task_ref", "started_at"}


def _snapshot():
    nested_job = {
        "id": "j_nested", "status": "running", "task_ref": "1.1_impl",
        "started_at": "2026-12-25T10:00:00+00:00",
    }
    return {
        "session_id": "sess_v12",
        "project_id": "local:project",
        "scope": "local",
        "display_name": "project",
        "run_started_at": "2026-12-25T09:00:00+00:00",
        "plans": [{
            "name": "plan_folder",
            "plan_name": "plan_folder",
            "total": 1,
            "status_counts": {"in_progress": 1},
            "job_status_counts": {"running": 1},
            "waves": [{
                "id": 1,
                "total": 1,
                "status_counts": {"in_progress": 1},
                "tasks": [{
                    "id": "1.1_impl",
                    "task_ref": "1.1_impl",
                    "status": "in_progress",
                    "jobs": [nested_job],
                }],
            }],
        }],
        "tasks": [{
            "id": "1.1_impl",
            "task_ref": "1.1_impl",
            "status": "in_progress",
            "jobs": [nested_job],
        }],
        "jobs": [{
            "id": "j_top", "status": "running", "task_ref": "1.1_impl",
            "started_at": "2026-12-25T10:00:00+00:00",
        }],
        "task_status_counts": {"in_progress": 1},
        "job_status_counts": {"running": 1},
        "last_event": None,
        "last_activity_at": "2026-12-25T10:00:01+00:00",
        "snapshot_at": "2026-12-25T10:00:02+00:00",
        "calls": [{
            "id": "call_1", "role": "validator:quality",
            "model": "openai/gpt-5-mini", "task_ref": "1.1_impl",
            "started_at": "2026-12-25T10:00:00+00:00",
        }],
    }


def _strip_join_keys(body):
    body = dict(body)
    body.pop("calls", None)
    body["plans"] = [
        {**{k: v for k, v in plan.items() if k != "plan_name"},
         "waves": [
             {**wave, "tasks": [
                 {**{k: v for k, v in task.items() if k != "task_ref"},
                  "jobs": [
                      {k: v for k, v in job.items() if k != "task_ref"}
                      for job in task.get("jobs", [])
                  ]}
                 for task in wave.get("tasks", [])
             ]}
             for wave in plan.get("waves", [])
         ]}
        for plan in body["plans"]
    ]
    body["tasks"] = [
        {**{k: v for k, v in task.items() if k != "task_ref"},
         "jobs": [{k: v for k, v in job.items() if k != "task_ref"}
                  for job in task.get("jobs", [])]}
        for task in body["tasks"]
    ]
    body["jobs"] = [
        {k: v for k, v in job.items() if k != "task_ref"}
        for job in body["jobs"]
    ]
    return body


def _schema():
    return TypeAdapter(LivenessSnapshotV12).json_schema()


def test_snapshot_with_join_keys_and_calls_validates():
    validate(_snapshot(), _schema())
    TypeAdapter(LivenessSnapshotV12).validate_python(_snapshot())


def test_snapshot_without_new_keys_validates():
    body = _strip_join_keys(_snapshot())
    assert "calls" not in body
    assert "plan_name" not in body["plans"][0]
    assert "task_ref" not in body["tasks"][0]
    assert "task_ref" not in body["jobs"][0]
    validate(body, _schema())
    TypeAdapter(LivenessSnapshotV12).validate_python(body)


def test_v6_snapshot_validates_against_v12_schema():
    body = _strip_join_keys(_snapshot())
    validate(body, TypeAdapter(LivenessSnapshotV6).json_schema())
    validate(body, _schema())


def test_calls_entries_require_the_five_declared_keys():
    schema = _schema()
    call_schema = schema["$defs"]["LivenessCall"]
    assert set(call_schema["required"]) == CALL_KEYS
    assert set(call_schema["properties"]) == CALL_KEYS
    for missing in sorted(CALL_KEYS):
        body = _snapshot()
        body["calls"][0].pop(missing)
        with pytest.raises(ValidationError):
            validate(body, schema)
