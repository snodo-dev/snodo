"""Background plan tasks record their start under the stored plan task id."""

import json
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from snodo.cli.commands.run_cmd import _execute_task
from snodo.compiler.models import Mode, Protocol, Validator
from snodo.core.interfaces import Task
from snodo.engine.closure import ClosureNode
from snodo.paths import derive_task_id


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / ".snodo").mkdir()
    monkeypatch.chdir(tmp_path)
    for key in (
        "SNODO_JOB_ID",
        "SNODO_PLAN_JOB",
        "SNODO_BENCHMARK",
        "SNODO_PROJECT_ROOT",
        "SNODO_WORKTREE_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def _protocol():
    return Protocol(
        protocol_id="test",
        name="Test",
        version="1.0.0",
        initial_mode="producer",
        modes=[Mode(mode_id="producer", name="Producer", tools=["edit"])],
        validators=[Validator(validator_id="v1", validator_type="security")],
    )


def _args():
    return SimpleNamespace(
        model="mock",
        protocol="protocol.yml",
        no_isolation=True,
        retain_worktree=False,
    )


def _run(project, task):
    closure = ClosureNode(task_id=task.id, depth=0, outcome="resolved")
    with patch("snodo.engine.closure.run_to_closure", return_value=({}, closure)), \
         patch("snodo.cli.commands.run_cmd._setup_memory", return_value=(None, None, None)), \
         patch("snodo.cli.commands.run_cmd._resolve_session", return_value=(None, "producer")), \
         patch("snodo.infrastructure.worktree.setup_for_task", return_value="/fake/wt"), \
         patch("snodo.infrastructure.worktree.teardown_task_worktree"), \
         patch("snodo.cli.commands.run_cmd._build_graph", return_value=(MagicMock(), None)), \
         patch("snodo.cli.commands.run_cmd._report_closure", return_value=0), \
         patch("snodo.cli.commands.run_cmd.cloud_liveness.install"), \
         patch("snodo.cli.commands.run_cmd.cloud_liveness.uninstall"), \
         patch("snodo.cli.commands.run_cmd._should_auto_merge", return_value=False):
        return _execute_task(_args(), _protocol(), task, "mock")


def _job(project, job_id, task_json):
    job_dir = project / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps(task_json))
    (job_dir / "state.json").write_text(json.dumps({"status": "running"}))
    return job_dir


def _read_task_state(project, task_id):
    path = project / ".snodo" / "tasks" / task_id / "state.json"
    return json.loads(path.read_text())


def test_background_plan_task_records_start_under_plan_task_id(project, monkeypatch):
    spec = "Implement the plan task"
    hash_id = derive_task_id(spec)
    plan_task_id = "1.2_plan-task"
    job_id = "j_plan_task_1"
    _job(project, job_id, {"task_id": plan_task_id, "description": spec})
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    assert _run(project, Task(id=hash_id, spec=spec)) == 0

    state = _read_task_state(project, plan_task_id)
    assert state["task_id"] == plan_task_id
    assert state["description"] == spec
    assert state["created_at"]
    assert state["started_at"]
    assert state["job_id"] == job_id
    assert state["pid"] == os.getpid()
    assert not (project / ".snodo" / "tasks" / hash_id).exists()


def test_run_without_stored_task_id_records_under_hash_id(project):
    spec = "Implement the plan task"
    hash_id = derive_task_id(spec)

    assert _run(project, Task(id=hash_id, spec=spec)) == 0

    state = _read_task_state(project, hash_id)
    assert state["task_id"] == hash_id
    assert state["description"] == spec
    assert state["started_at"]
    assert state["pid"] == os.getpid()
    assert "job_id" not in state


def test_second_start_for_plan_task_archives_prior_attempt(project, monkeypatch):
    spec = "Implement the plan task"
    hash_id = derive_task_id(spec)
    plan_task_id = "1.2_plan-task"
    job_id = "j_plan_task_1"
    _job(project, job_id, {"task_id": plan_task_id, "description": spec})
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    assert _run(project, Task(id=hash_id, spec=spec)) == 0
    assert _run(project, Task(id=hash_id, spec=spec)) == 0

    task_dir = project / ".snodo" / "tasks" / plan_task_id
    attempts = list((task_dir / "attempts").glob("*.json"))
    assert len(attempts) == 1
    archived = json.loads(attempts[0].read_text())
    assert archived["task_id"] == plan_task_id
    assert archived["description"] == spec
    assert archived["job_id"] == job_id
    assert archived["status"] == "completed"
    assert _read_task_state(project, plan_task_id)["job_id"] == job_id
    assert not (project / ".snodo" / "tasks" / hash_id).exists()
