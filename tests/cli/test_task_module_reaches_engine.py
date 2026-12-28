"""A task's declared module reaches the engine's quality validator.

The module's own test command is used when the task names a declared module,
and the protocol's default command is used for a task without a module.
"""

import json
import subprocess
from pathlib import Path

from snodo.cli.main import main
from snodo.paths import derive_task_id


_PROTOCOL = """
protocol_id: "test_module_identity"
name: "Test Module Identity Protocol"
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
      test_command: "echo default-test-command"
    criteria: ["Pass quality"]
modules:
  - module_id: "worker"
    paths: ["worker"]
    tooling:
      test_command: "echo module-test-command"
disagreement_policy: "unanimous"
""".strip()


def _git(project: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(project), capture_output=True, check=True)


def _make_project(tmp_path, monkeypatch) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    _git(project, "init")
    _git(project, "config", "user.email", "test@test.com")
    _git(project, "config", "user.name", "Test")
    (project / "README.md").write_text("test\n")
    (project / "worker").mkdir()
    (project / "worker" / "__init__.py").write_text("")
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


def _quality_justifications(project: Path, spec: str) -> list[str]:
    task_id = derive_task_id(spec)
    state_file = project / ".snodo" / "tasks" / task_id / "state.json"
    state = json.loads(state_file.read_text())
    return [
        result.get("justification", "")
        for result in state["halt"].get("validator_results", [])
        if result.get("validator_id") == "quality"
    ]


def test_mock_task_with_module_runs_module_test_command(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    spec = "implement worker change"

    assert main(["run", "--mock", "--no-isolation", "--module", "worker", spec]) == 0

    justifications = _quality_justifications(project, spec)
    assert justifications
    assert all("Command: echo module-test-command (exit code 0)" in j for j in justifications)
    assert all("echo default-test-command" not in j for j in justifications)


def test_mock_task_without_module_runs_default_test_command(tmp_path, monkeypatch):
    project = _make_project(tmp_path, monkeypatch)
    spec = "implement unscoped change"

    assert main(["run", "--mock", "--no-isolation", spec]) == 0

    justifications = _quality_justifications(project, spec)
    assert justifications
    assert all("Command: echo default-test-command (exit code 0)" in j for j in justifications)
    assert all("echo module-test-command" not in j for j in justifications)
