"""End-to-end pin for liveness join keys across lease interfaces.

One temporary project exercises the real snapshot builder, in-flight call
store and per-lease wire shaping: a running plan with a fresh-start job and
two live calls becomes joinable at interface 12, degrades to today's body at
interface 11, and never carries local paths or private task fields off the
machine.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import patch

import pytest

from snodo.infrastructure import cloud_liveness, inflight_calls
from snodo.infrastructure.inflight_calls import begin_call
from snodo.infrastructure.liveness_join import JOIN_MIN_INTERFACE, wire_for_lease

SESSION_ID = "sess_liveness_join"
PROJECT_ID = "local:liveness-join"
PLAN_NAME = "join-plan"
TASK_IMPL = "1.1_impl"
TASK_VERIFY = "1.2_verify"
JOB_ID = "j_0123456789ab"
STARTED = 1_800_000_000.0
PRIVATE_SPEC = "PRIVATE-TASK-SPEC-do-not-ship"
CALL_KEYS = {"id", "role", "model", "task_ref", "started_at"}
MAX_BODY_BYTES = 64 * 1024


class Project(NamedTuple):
    root: Path
    home: Path
    job_dir: Path


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _all_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _all_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _all_keys(item)


@pytest.fixture
def project(tmp_path):
    """A temp project with one begun plan, a fresh-start job and two calls."""
    root = tmp_path / "project"
    home = tmp_path / "home"

    _write_json(home / "sessions" / f"{SESSION_ID}.json", {
        "session_id": SESSION_ID,
        "project_id": PROJECT_ID,
        "created_at": "2026-12-25T09:00:00+00:00",
    })

    plan_dir = root / ".snodo" / "plans" / PLAN_NAME
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "plan.yml").write_text(
        "waves:\n"
        "  - id: 1\n"
        f"    tasks: ['{TASK_IMPL}', '{TASK_VERIFY}']\n",
        encoding="utf-8",
    )
    _write_json(plan_dir / "status.json", {
        "tasks": {TASK_IMPL: "in_progress", TASK_VERIFY: "pending"},
    })

    job_dir = root / ".snodo" / "jobs" / JOB_ID
    _write_json(job_dir / "state.json", {
        "status": "running",
        "started_at": STARTED,
        "pid": os.getpid(),
        "stdout": PRIVATE_SPEC,
    })
    _write_json(job_dir / "task.json", {
        "task_id": f"{TASK_IMPL}_fresh_{JOB_ID}",
        "description": PRIVATE_SPEC,
    })

    clock = SimpleNamespace(time=lambda: STARTED)
    with patch.object(cloud_liveness, "resolve_home", lambda: home), \
            patch.object(inflight_calls, "time", clock):
        begin_call(job_dir, "call_coder", "coder", "openai/gpt-5", TASK_IMPL)
        begin_call(
            job_dir, "call_validator", "validator:quality",
            "openai/gpt-5-mini", TASK_IMPL,
        )
        yield Project(root=root, home=home, job_dir=job_dir)


def test_liveness_join_end_to_end(project):
    snapshot = cloud_liveness.build_liveness_snapshot(
        SESSION_ID, str(project.root),
    )
    assert snapshot is not None
    assert snapshot["project_id"] == PROJECT_ID

    assert JOIN_MIN_INTERFACE == 12
    at_12 = wire_for_lease(snapshot, 12)
    at_11 = wire_for_lease(snapshot, 11)

    # Interface 12 carries the join keys and the top-level project identity.
    assert at_12["project_id"] == PROJECT_ID
    plan = at_12["plans"][0]
    assert plan["name"] == PLAN_NAME
    assert plan["plan_name"] == PLAN_NAME
    assert "project" not in plan

    assert len(plan["waves"]) == 1
    nodes = {task["id"]: task for task in plan["waves"][0]["tasks"]}
    assert set(nodes) == {TASK_IMPL, TASK_VERIFY}
    assert all(node["task_ref"] == node["id"] for node in nodes.values())
    task = nodes[TASK_IMPL]
    assert task["task_ref"] == TASK_IMPL
    assert len(task["jobs"]) == 1
    job = task["jobs"][0]
    assert job["id"] == JOB_ID
    assert job["task_ref"] == TASK_IMPL
    assert at_12["jobs"] == []

    calls = at_12["calls"]
    assert len(calls) == 2
    assert {call["role"] for call in calls} == {"coder", "validator:quality"}
    assert all(set(call) == CALL_KEYS for call in calls)
    assert all(call["task_ref"] == TASK_IMPL for call in calls)

    # Interface 11 loses every new join key while keeping today's body.
    keys_11 = set(_all_keys(at_11))
    assert keys_11.isdisjoint({"plan_name", "task_ref", "calls"})
    assert set(at_11) == {
        "session_id", "project_id", "scope", "display_name", "run_started_at",
        "plans", "tasks", "jobs", "recons", "task_status_counts",
        "job_status_counts", "last_event", "last_activity_at", "snapshot_at",
    }
    assert at_11["project_id"] == PROJECT_ID
    plan_11 = at_11["plans"][0]
    assert plan_11["name"] == PLAN_NAME
    assert plan_11["total"] == 2
    assert plan_11["status_counts"] == {"in_progress": 1, "pending": 1}
    nodes_11 = {task["id"]: task for task in plan_11["waves"][0]["tasks"]}
    assert nodes_11[TASK_IMPL]["status"] == "in_progress"
    assert nodes_11[TASK_VERIFY]["status"] == "pending"
    assert nodes_11[TASK_IMPL]["jobs"][0]["id"] == JOB_ID
    assert nodes_11[TASK_IMPL]["jobs"][0]["status"] == "running"

    # Nothing private or path-shaped leaves, and the 12 body fits the cap.
    serialized_12 = json.dumps(at_12)
    serialized_11 = json.dumps(at_11)
    for serialized in (serialized_12, serialized_11):
        assert str(project.root) not in serialized
        assert str(project.root.parent) not in serialized
        assert PRIVATE_SPEC not in serialized
    assert len(serialized_12.encode("utf-8")) < MAX_BODY_BYTES
