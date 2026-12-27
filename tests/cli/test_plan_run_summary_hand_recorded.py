"""Hand-recorded completions in ``snodo plan status --run-summary``.

FILE: tests/cli/test_plan_run_summary_hand_recorded.py

A task an operator marked completed in the plan's ``status.json`` (status
``completed`` with ``judged: False``) reads as completed and delivered in the
run summary, while engine completions and plans without ``status.json`` keep
their existing output.
"""

import json
from types import SimpleNamespace

import pytest

from snodo.cli.commands.plan_cmd import plan_command


@pytest.fixture
def plan_env(tmp_path, monkeypatch):
    """Create an isolated project root with a protocol and PlannerMCP."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    snodo_dir = project_dir / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text(
        """
protocol_id: "test_plan_p"
name: "Test Plan Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
validators:
  - validator_id: "quality"
    validator_type: "quality"
    tooling:
      test_command: "pytest"
    criteria: ["Pass quality"]
modules:
  - module_id: "core"
    paths: ["src/core"]
    tooling:
      test_command: "pytest tests/core"
disagreement_policy: "unanimous"
""".strip()
    )
    monkeypatch.chdir(project_dir)
    monkeypatch.setattr(
        "snodo.infrastructure.paths.require_project_root",
        lambda: str(project_dir),
    )
    return project_dir


def _planner(project_dir):
    from snodo.mcp.planner import PlannerMCP
    return PlannerMCP(str(project_dir))


def _write_job(project_dir, job_id, task_json, state_json):
    job_dir = project_dir / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps(task_json))
    (job_dir / "state.json").write_text(json.dumps(state_json))
    return job_dir


def _plan_with_blocker_job(project_dir, name, task_id):
    planner = _planner(project_dir)
    planner.decompose("Test plan", name)
    planner.generate_spec(name, task_id, "spec")
    _write_job(
        project_dir,
        "j_summary",
        {"plan_name": name},
        {"status": "completed", "job_type": "plan"},
    )
    _write_job(
        project_dir,
        "j_blocked",
        {"task_id": task_id, "parent_job": "j_summary"},
        {
            "status": "blocked",
            "halt": {
                "halt_type": "validator_block",
                "final_decision": "blocker",
                "attempts": {"total": 2},
            },
            "duration_seconds": 8,
        },
    )
    return planner


def _run_summary(project_dir, name, json_output=False):
    return plan_command(
        SimpleNamespace(
            plan_action="status",
            name=name,
            run_summary=True,
            json_output=json_output,
        )
    )


def test_hand_completed_entry_reports_completed_and_delivered(plan_env, capsys):
    """A status.json entry with status completed and judged False overrides
    a blocker job state in both the human and JSON summaries."""
    task_id = "1.1_task"
    planner = _plan_with_blocker_job(plan_env, "p_hand", task_id)
    planner.update_status(
        "p_hand",
        task_id,
        "completed",
        completed_by="operator",
        judged=False,
    )

    assert _run_summary(plan_env, "p_hand", json_output=False) == 0
    human = capsys.readouterr().out
    assert f"{task_id}: outcome=completed" in human
    assert "delivered=yes" in human
    assert "delivered=1" in human

    assert _run_summary(plan_env, "p_hand", json_output=True) == 0
    payload = json.loads(capsys.readouterr().out)
    row = payload["tasks"][0]
    assert row["task_id"] == task_id
    assert row["outcome"] == "completed"
    assert row["delivered"] is True
    assert row["halt_type"] == "validator_block"
    assert payload["totals"]["delivered"] == 1


def test_engine_completed_entry_without_judged_key_leaves_row_unchanged(plan_env, capsys):
    """An engine-written completed entry with no judged key does not overlay."""
    task_id = "1.1_task"
    planner = _planner(plan_env)
    planner.decompose("Test plan", "p_engine")
    planner.generate_spec("p_engine", task_id, "spec")
    _write_job(
        plan_env,
        "j_summary",
        {"plan_name": "p_engine"},
        {"status": "completed", "job_type": "plan"},
    )
    _write_job(
        plan_env,
        "j_completed",
        {"task_id": task_id, "parent_job": "j_summary"},
        {
            "status": "completed",
            "halt": {
                "halt_type": "complete",
                "final_decision": "resolved",
                "attempts": {"total": 1},
            },
            "delivered_branch": f"task/{task_id}",
        },
    )
    planner.update_status("p_engine", task_id, "completed")

    assert _run_summary(plan_env, "p_engine", json_output=True) == 0
    payload = json.loads(capsys.readouterr().out)
    row = payload["tasks"][0]
    assert row["outcome"] == "resolved"
    assert row["halt_type"] == "complete"
    assert row["delivered"] is True
    assert payload["totals"]["delivered"] == 1

    assert _run_summary(plan_env, "p_engine", json_output=False) == 0
    human = capsys.readouterr().out
    assert f"{task_id}: outcome=resolved" in human
    assert "delivered=yes" in human


def test_missing_status_json_leaves_output_unchanged(plan_env, capsys):
    """Without status.json the blocker row is reported exactly as before."""
    task_id = "1.1_task"
    planner = _plan_with_blocker_job(plan_env, "p_missing", task_id)
    status_path = planner.plans_dir / "p_missing" / "status.json"
    if status_path.exists():
        status_path.unlink()

    assert _run_summary(plan_env, "p_missing", json_output=False) == 0
    human = capsys.readouterr().out
    assert f"{task_id}: outcome=blocker" in human
    assert "delivered=no" in human
    assert "delivered=0" in human

    assert _run_summary(plan_env, "p_missing", json_output=True) == 0
    payload = json.loads(capsys.readouterr().out)
    row = payload["tasks"][0]
    assert row["outcome"] == "blocker"
    assert row["delivered"] is False
    assert row["halt_type"] == "validator_block"
    assert payload["totals"]["delivered"] == 0
