"""`PlannerMCP.record_status` mirrors hand completion into the task state file.

FILE: tests/mcp/test_planner_record_status_state.py

The MCP `record_task_status` tool calls `PlannerMCP.record_status`, which
writes the plan's status.json and the hand-record audit event. When the
recorded status is `completed`, an existing `.snodo/tasks/<task_id>/state.json`
must carry the same completion fields `snodo task complete` writes, so every
reader of that file sees the recorded result instead of the engine's old
`blocked` status.
"""

import json
import logging
from pathlib import Path

import pytest

from snodo.infrastructure.audit import AuditLog
from snodo.mcp.planner import PlannerMCP


def _make_planner(tmp_path: Path) -> tuple[PlannerMCP, AuditLog, Path]:
    snodo = tmp_path / ".snodo"
    plan_dir = snodo / "plans" / "ship"
    plan_dir.mkdir(parents=True)
    (plan_dir / "status.json").write_text(json.dumps({
        "tasks": {
            "1.1_task": {"status": "blocked"},
            "2.1_task": {"status": "pending"},
        },
    }))
    audit = AuditLog(str(snodo / "audit.log"))
    return PlannerMCP(str(tmp_path), audit_log=audit), audit, plan_dir


def _task_dir(tmp_path: Path, task_id: str) -> Path:
    task_dir = tmp_path / ".snodo" / "tasks" / task_id
    task_dir.mkdir(parents=True)
    return task_dir


def test_completed_updates_existing_task_state_and_preserves_other_keys(tmp_path):
    planner, audit, plan_dir = _make_planner(tmp_path)
    state_path = _task_dir(tmp_path, "1.1_task") / "state.json"
    state_path.write_text(json.dumps({
        "status": "blocked",
        "started_at": "2026-01-01T00:00:00+00:00",
        "attempts": 2,
        "halt": {"status": "blocked", "reason": "validator_unavailable"},
    }))

    result = planner.record_status(
        "ship", "1.1_task", "completed", "alice",
        recorded_at="2026-12-26T12:00:00+00:00",
    )

    updated = json.loads(state_path.read_text())
    assert updated == {
        "status": "completed",
        "started_at": "2026-01-01T00:00:00+00:00",
        "attempts": 2,
        "halt": {"status": "blocked", "reason": "validator_unavailable"},
        "completed_by": "alice",
        "completed_at": "2026-12-26T12:00:00+00:00",
        "judged": False,
    }
    plan_entry = json.loads((plan_dir / "status.json").read_text())["tasks"]["1.1_task"]
    assert plan_entry["status"] == "completed"
    assert plan_entry["completed_by"] == "alice"
    assert plan_entry["completed_at"] == "2026-12-26T12:00:00+00:00"
    assert plan_entry["judged"] is False
    assert result["status"] == "completed"
    assert result["judged"] is False
    events = audit.get_history(event_type="task_completed_by_hand")
    assert len(events) == 1
    assert events[0].data["task_ref"] == "1.1_task"


@pytest.mark.parametrize(
    "status", ["pending", "in_progress", "blocked", "errored", "unmerged"],
)
def test_non_completed_status_leaves_task_state_byte_identical(tmp_path, status):
    planner, _, _ = _make_planner(tmp_path)
    state_path = _task_dir(tmp_path, "1.1_task") / "state.json"
    original = b'{"status": "blocked", "halt": {"status": "blocked"}}\n'
    state_path.write_bytes(original)

    result = planner.record_status("ship", "1.1_task", status, "alice")

    assert state_path.read_bytes() == original
    assert result["status"] == status


def test_missing_task_state_file_stays_missing(tmp_path):
    planner, _, _ = _make_planner(tmp_path)
    task_dir = tmp_path / ".snodo" / "tasks" / "1.1_task"
    state_path = task_dir / "state.json"

    planner.record_status("ship", "1.1_task", "completed", "alice")

    assert not state_path.exists()
    assert not task_dir.exists()


def test_malformed_task_state_file_warns_and_carries_on(tmp_path, caplog):
    planner, audit, plan_dir = _make_planner(tmp_path)
    state_path = _task_dir(tmp_path, "1.1_task") / "state.json"
    state_path.write_text("{not valid json")

    with caplog.at_level(logging.WARNING):
        result = planner.record_status(
            "ship", "1.1_task", "completed", "alice",
            recorded_at="2026-12-26T12:00:00+00:00",
        )

    assert result == {
        "event_type": "task_completed_by_hand",
        "status": "completed",
        "task_id": "1.1_task",
        "plan": "ship",
        "who": "alice",
        "recorded_at": "2026-12-26T12:00:00+00:00",
        "notes": None,
        "judged": False,
    }
    assert state_path.read_text() == "{not valid json"
    plan_entry = json.loads((plan_dir / "status.json").read_text())["tasks"]["1.1_task"]
    assert plan_entry["status"] == "completed"
    events = audit.get_history(event_type="task_completed_by_hand")
    assert len(events) == 1
    assert events[0].data["task_ref"] == "1.1_task"
    assert any(
        "Could not update task state file for 1.1_task" in record.getMessage()
        for record in caplog.records
    )


def test_task_id_traversal_is_refused(tmp_path):
    planner, _, plan_dir = _make_planner(tmp_path)
    evil_id = "1.1_../../../escape"
    status_data = json.loads((plan_dir / "status.json").read_text())
    status_data["tasks"][evil_id] = {"status": "blocked"}
    (plan_dir / "status.json").write_text(json.dumps(status_data))
    escape_dir = tmp_path / ".snodo" / "escape"
    escape_dir.mkdir()
    escape_state = escape_dir / "state.json"
    escape_state.write_text(json.dumps({"status": "blocked"}))

    planner.record_status("ship", evil_id, "completed", "alice")

    assert json.loads(escape_state.read_text()) == {"status": "blocked"}
