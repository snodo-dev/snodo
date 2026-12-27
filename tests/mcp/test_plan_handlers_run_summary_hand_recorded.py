"""Hand-recorded completions are reported in `get_plan`'s run_summary.

FILE: tests/mcp/test_plan_handlers_run_summary_hand_recorded.py

`PlanToolHandler._run_summary` overlays a task's status.json entry onto the
summarize_task result through `apply_hand_record`. A hand-completed entry
(status completed, judged False) reports outcome completed and delivered, and
the run totals follow the overlaid rows. Any other entry, and a missing
status.json, leaves the summary exactly as the engine recorded it.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

from snodo.mcp.plan_handlers import PlanToolHandler

_PLAN = {"waves": [{"id": 1, "tasks": ["1.1_task"]}]}


def _handler(tmp_path):
    return PlanToolHandler(SimpleNamespace(planner=SimpleNamespace(
        plans_dir=tmp_path / ".snodo" / "plans",
        project_root=str(tmp_path),
    )))


def _write_job_state(tmp_path):
    job_dir = tmp_path / ".snodo" / "jobs" / "j_task_1"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(json.dumps({
        "status": "blocked",
        "halt": {
            "final_decision": "blocker",
            "halt_type": "validator_error",
            "attempts": {"total": 2},
        },
        "duration_seconds": 12.5,
        "cost": {"cost_usd": 0.25},
    }))


def _write_plan_status(tmp_path, tasks):
    plan_dir = tmp_path / ".snodo" / "plans" / "ship"
    plan_dir.mkdir(parents=True)
    (plan_dir / "status.json").write_text(json.dumps({"tasks": tasks}))


def _summary(tmp_path):
    handler = _handler(tmp_path)
    with patch("snodo.jobs.index_plan_jobs", return_value=(
        "j_plan_1",
        {"1.1_task": {"id": "j_task_1", "duration_seconds": 12.5}},
    )):
        return handler._run_summary("ship", _PLAN)


def test_hand_completed_task_is_completed_and_delivered_in_summary(tmp_path):
    _write_job_state(tmp_path)
    _write_plan_status(tmp_path, {
        "1.1_task": {
            "status": "completed",
            "completed_by": "alice",
            "completed_at": "2026-12-26T12:00:00+00:00",
            "judged": False,
        },
    })

    summary = _summary(tmp_path)

    assert summary["tasks"] == [{
        "task_id": "1.1_task",
        "outcome": "completed",
        "halt_type": "validator_error",
        "attempts": 2,
        "duration_seconds": 12.5,
        "cost_usd": 0.25,
        "delivered": True,
    }]
    assert summary["totals"] == {
        "task_count": 1,
        "attempts": 2,
        "duration_seconds": 12.5,
        "cost_usd": 0.25,
        "unknown_cost_runs": 0,
        "delivered": 1,
    }


def test_engine_completed_entry_without_judged_leaves_row_unchanged(tmp_path):
    _write_job_state(tmp_path)
    _write_plan_status(tmp_path, {"1.1_task": {"status": "completed"}})

    summary = _summary(tmp_path)

    assert summary["tasks"][0]["outcome"] == "blocker"
    assert summary["tasks"][0]["delivered"] is False
    assert summary["totals"]["delivered"] == 0


def test_blocked_entry_leaves_row_unchanged(tmp_path):
    _write_job_state(tmp_path)
    _write_plan_status(tmp_path, {"1.1_task": {"status": "blocked", "judged": False}})

    summary = _summary(tmp_path)

    assert summary["tasks"][0]["outcome"] == "blocker"
    assert summary["tasks"][0]["delivered"] is False
    assert summary["totals"]["delivered"] == 0


def test_missing_status_json_leaves_summary_unchanged(tmp_path):
    _write_job_state(tmp_path)

    summary = _summary(tmp_path)

    assert summary == {
        "run_job_id": "j_plan_1",
        "tasks": [{
            "task_id": "1.1_task",
            "outcome": "blocker",
            "halt_type": "validator_error",
            "attempts": 2,
            "duration_seconds": 12.5,
            "cost_usd": 0.25,
            "delivered": False,
        }],
        "totals": {
            "task_count": 1,
            "attempts": 2,
            "duration_seconds": 12.5,
            "cost_usd": 0.25,
            "unknown_cost_runs": 0,
            "delivered": 0,
        },
    }
