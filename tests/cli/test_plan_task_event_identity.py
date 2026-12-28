"""Recorded task events keep the task's plan identity.

A plan task's audit events carry plan_name and plan_wave; a task outside a
plan carries neither key.
"""

import json
import subprocess
from pathlib import Path
import yaml

from snodo.cli.commands.plan_run import _run_plan
from snodo.cli.commands.run_cmd import RunArgs
from snodo.cli.main import main
from snodo.infrastructure.audit import get_audit_log

_PROTOCOL = """
protocol_id: "test_plan_identity"
name: "Test Plan Identity Protocol"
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
      test_command: "echo test passed"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()

_IDENTITY_EVENTS = ("task_classified", "dispatch", "task_complete")


def _git(project: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(project), capture_output=True, check=True)


def _make_project(tmp_path, monkeypatch) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    _git(project, "init")
    _git(project, "config", "user.email", "test@test.com")
    _git(project, "config", "user.name", "Test")
    (project / "README.md").write_text("test\n")
    _git(project, "add", ".")
    _git(project, "commit", "-m", "init")
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text(_PROTOCOL)
    monkeypatch.chdir(project)
    monkeypatch.setattr(
        "snodo.infrastructure.paths.require_project_root",
        lambda: str(project),
    )
    return project


def _create_plan(project: Path, plan_name: str, task_id: str) -> None:
    from snodo.mcp.planner import PlannerMCP

    planner = PlannerMCP(str(project))
    planner.decompose("Build test task", plan_name)
    plan_dir = planner.plans_dir / plan_name
    plan_file = plan_dir / "plan.yml"
    plan_data = yaml.safe_load(plan_file.read_text())
    plan_data["waves"] = [{"id": 1, "tasks": [task_id]}]
    plan_file.write_text(yaml.dump(plan_data))
    (plan_dir / "status.json").write_text(
        json.dumps({"version": "1.0", "tasks": {task_id: "pending"}})
    )
    wave_dir = plan_dir / "wave_1"
    wave_dir.mkdir(parents=True, exist_ok=True)
    (wave_dir / f"{task_id}_task.md").write_text(
        "INTENT: Test task intent.\nCONSTRAINTS: Do not break tests."
    )
    _git(project, "add", ".")
    _git(project, "commit", "-m", "add plan and spec")


def _events_by_type() -> dict[str, list]:
    events: dict[str, list] = {}
    for event in get_audit_log().get_history():
        events.setdefault(event.event_type, []).append(event)
    return events


def test_mock_plan_task_events_carry_plan_name_and_wave(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    _create_plan(project, "events_plan", "1.1_test")

    monkeypatch.setattr(
        "snodo.cli.commands.run_cmd._should_auto_merge", lambda *a, **k: True
    )
    monkeypatch.setattr(
        "snodo.cli.commands.run_cmd._merge_on_success",
        lambda *a, **k: (0, False, "test-branch"),
    )
    args = RunArgs(plan="events_plan", mock=True, no_isolation=True)
    assert _run_plan(args) == 0

    events = _events_by_type()
    for event_type in _IDENTITY_EVENTS:
        matching = [
            event for event in events.get(event_type, [])
            if event.data.get("task_ref") == "1.1_test"
        ]
        assert matching, f"no {event_type} event for plan task"
        for event in matching:
            assert event.data["plan_name"] == "events_plan"
            assert event.data["plan_wave"] == "1"


def test_mock_task_outside_plan_records_no_plan_keys(tmp_path, monkeypatch):
    _make_project(tmp_path, monkeypatch)
    task_desc = "implement calculator function"
    assert main(["run", "--mock", task_desc]) == 0

    events = _events_by_type()
    for event_type in _IDENTITY_EVENTS:
        matching = events.get(event_type, [])
        assert matching, f"no {event_type} event for non-plan task"
        for event in matching:
            assert "plan_name" not in event.data
            assert "plan_wave" not in event.data
