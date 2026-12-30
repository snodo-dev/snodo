"""Tests for wave-check faults versus genuine objections.

FILE: tests/cli/test_wave_check_fault.py

A wave check that cannot be made because of an operational/provider fault
records the wave tasks as ``errored``; a genuine validator objection keeps
them ``blocked``; when both happen, the objection wins; and a second plan run
tries the wave again after a fault.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

from snodo.cli.commands.plan_run import _run_plan
from snodo.core.interfaces import ValidatorResult
from snodo.mcp.planner import PlannerMCP


@pytest.fixture
def wave_project_env(tmp_path, monkeypatch):
    """Create an isolated project with a wave-scoped pre-execute validator."""
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    snodo_dir = project_dir / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text(
        """
protocol_id: "test_wave_check"
name: "Test Wave Check Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality", "architecture"]
validators:
  - validator_id: "quality"
    validator_type: "quality"
    tooling:
      test_command: "pytest"
    criteria: ["Pass quality"]
  - validator_id: "architecture"
    validator_type: "quality"
    scope: "wave"
    evaluation_phase: "pre_execute"
    criteria: ["Check architecture"]
disagreement_policy: "unanimous"
""".strip()
    )
    (project_dir / "conftest.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "src_path = Path(__file__).parent / 'src'\n"
        "sys.path.insert(0, str(src_path))\n"
    )

    monkeypatch.chdir(project_dir)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(project_dir))
    return project_dir


def _create_plan(planner: PlannerMCP, name: str) -> str:
    plan_dir = planner.plans_dir / name
    plan_dir.mkdir(parents=True, exist_ok=True)
    plan_data = {
        "name": name,
        "intent": "Check wave faults",
        "waves": [
            {"id": "1", "tasks": ["task_1_1"], "depends_on": []},
            {"id": "2", "tasks": ["task_2_1"], "depends_on": ["1"]},
        ],
    }
    status_data = {
        "plan_name": name,
        "tasks": {
            "task_1_1": {"status": "pending"},
            "task_2_1": {"status": "pending"},
        },
    }
    (plan_dir / "plan.yml").write_text(yaml.dump(plan_data))
    (plan_dir / "status.json").write_text(json.dumps(status_data, indent=2))
    for wave_id, task_id in (("1", "task_1_1"), ("2", "task_2_1")):
        wave_dir = plan_dir / f"wave_{wave_id}"
        wave_dir.mkdir(exist_ok=True)
        (wave_dir / f"{task_id}_task.md").write_text(f"Spec for {task_id}")
    return name


def _args(plan_name: str, *, mock: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        protocol=".snodo/protocol.yml",
        model=None,
        plan=plan_name,
        wave="1",
        mock=mock,
        interactive=False,
        no_isolation=True,
    )


def _rate_limit_result() -> ValidatorResult:
    return ValidatorResult(
        validator_id="architecture",
        severity="blocker",
        justification=(
            "LLM validation failed due to operational error "
            "(RateLimitError): provider limit used up"
        ),
        error=True,
    )


def _objection_result() -> ValidatorResult:
    return ValidatorResult(
        validator_id="architecture",
        severity="blocker",
        justification="The module boundaries are not specified.",
    )


def test_rate_limit_marks_wave_tasks_errored_and_explains_retry(wave_project_env, capsys):
    planner = PlannerMCP(wave_project_env)
    plan_name = _create_plan(planner, "rate_limit_plan")

    with patch(
        "snodo.engine.validators.ValidatorRunner.run",
        return_value=[_rate_limit_result()],
    ):
        assert _run_plan(_args(plan_name)) == 1

    status = planner.get_status(plan_name)["tasks"]["task_1_1"]["status"]
    assert status == "errored"
    err = capsys.readouterr().err
    assert "Wave 1: wave check could not be made:" in err
    assert "RateLimitError" in err
    assert "provider limit used up" in err
    assert "Running the plan again tries it again." in err
    assert "blocked by wave-scoped validation" not in err


def test_unreadable_config_marks_wave_tasks_errored(wave_project_env, capsys):
    planner = PlannerMCP(wave_project_env)
    plan_name = _create_plan(planner, "unreadable_config_plan")

    with patch(
        "snodo.validators.runner.resolve_validator_completion",
        side_effect=OSError("validator config could not be read"),
    ):
        assert _run_plan(_args(plan_name, mock=False)) == 1

    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "errored"
    err = capsys.readouterr().err
    assert "Wave 1: wave check could not be made:" in err
    assert "validator config could not be read" in err
    assert "Running the plan again tries it again." in err


def test_objection_keeps_wave_tasks_blocked_with_existing_words(wave_project_env, capsys):
    planner = PlannerMCP(wave_project_env)
    plan_name = _create_plan(planner, "objection_plan")

    with patch(
        "snodo.engine.validators.ValidatorRunner.run",
        return_value=[_objection_result()],
    ):
        assert _run_plan(_args(plan_name)) == 1

    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "blocked"
    err = capsys.readouterr().err
    assert "Wave 1: blocked by wave-scoped validation:" in err
    assert "architecture: The module boundaries are not specified." in err
    assert "wave check could not be made" not in err


def test_objection_wins_when_wave_also_has_operational_fault(wave_project_env, capsys):
    planner = PlannerMCP(wave_project_env)
    plan_name = _create_plan(planner, "mixed_wave_plan")

    with patch(
        "snodo.engine.validators.ValidatorRunner.run",
        return_value=[_rate_limit_result(), _objection_result()],
    ):
        assert _run_plan(_args(plan_name)) == 1

    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "blocked"
    err = capsys.readouterr().err
    assert "Wave 1: blocked by wave-scoped validation:" in err
    assert "The module boundaries are not specified." in err
    assert "wave check could not be made" not in err


def test_second_run_tries_wave_again_after_fault(wave_project_env, capsys):
    planner = PlannerMCP(wave_project_env)
    plan_name = _create_plan(planner, "retry_fault_plan")
    wave_checks = []

    def run_validator(self, task, *args, **kwargs):
        wave_checks.append(task.id)
        if len(wave_checks) == 1:
            return [_rate_limit_result()]
        return [ValidatorResult(
            validator_id="architecture",
            severity="pass",
            justification="Architecture is sufficiently specified.",
        )]

    with patch("snodo.engine.validators.ValidatorRunner.run", run_validator):
        assert _run_plan(_args(plan_name)) == 1
        assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "errored"

        assert _run_plan(_args(plan_name)) == 0

    assert planner.get_status(plan_name)["tasks"]["task_1_1"]["status"] == "completed"
    assert wave_checks[:2] == ["wave:1", "wave:1"]
