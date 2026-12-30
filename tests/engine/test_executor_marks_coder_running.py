"""Tests that the executor records a running in-place coder in the job store."""

import json
import subprocess
from unittest.mock import MagicMock

import pytest

from snodo.coders.base import InPlaceCoderAdapter
from snodo.coders.subprocess_adapter import SubprocessCoderAdapter
from snodo.compiler.models import Mode, Protocol, Validator
from snodo.core.interfaces import CodeArtifact, Task
from snodo.infrastructure.inflight_calls import read_calls
from snodo.infrastructure.tokens import ValidationToken


def _git_workspace(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    (path / "README.md").write_text("# workspace\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)
    return path


def _protocol():
    return Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit"],
                validators=["security"],
            )
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check security"],
            )
        ],
        initial_mode="producer",
    )


class _ObservingCoder(InPlaceCoderAdapter):
    coder_name = "fake-inplace"
    model = "fake/model-1"

    def __init__(self, workspace, job_dir, seen, error=None):
        self._workspace = workspace
        self._job_dir = job_dir
        self._seen = seen
        self._error = error

    def _implement_in_place(self, spec):
        self._seen.append((spec, read_calls(self._job_dir)))
        if self._error is not None:
            raise self._error
        task_id = spec.project_context.get("task_id", "task")
        (self._workspace / f"produced_{task_id}.py").write_text("x = 1\n")
        return CodeArtifact(files=[])


class _PromptCoder(SubprocessCoderAdapter):
    coder_name = "fake-subprocess"
    model_prefix = "fake/"
    binary = "fake"

    def _build_argv(self, prompt, project_root, model):
        return []


def _setup(tmp_path, monkeypatch, job_id="j_executor_inflight"):
    project_root = tmp_path / "project"
    workspace = _git_workspace(project_root / "workspace")
    job_dir = project_root / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(project_root))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    return project_root, workspace, job_id, job_dir


def _run_executor(workspace, coder, task_id="task_exec"):
    from snodo.engine.loop import GraphBuilder

    builder = GraphBuilder(_protocol())
    task = Task(id=task_id, spec="Implement feature X")
    builder._default_executor(
        task,
        MagicMock(spec=ValidationToken),
        coder,
        None,
        None,
    )


def test_executor_records_running_coder_with_env_job_id(tmp_path, monkeypatch):
    _, workspace, job_id, job_dir = _setup(tmp_path, monkeypatch)
    seen = []
    coder = _ObservingCoder(workspace, job_dir, seen)

    _run_executor(workspace, coder)

    assert len(seen) == 1
    calls = seen[0][1]
    assert len(calls) == 1
    assert calls[0]["role"] == "coder"
    assert calls[0]["model"] == "fake/model-1"
    assert calls[0]["task_ref"] == "task_exec"
    assert read_calls(job_dir) == []
    state = json.loads((job_dir / "state.json").read_text())
    record = state["usage"][-1]
    assert record["job_id"] == job_id
    assert record["task_id"] == "task_exec"


def test_executor_clears_inflight_call_when_coder_fails(tmp_path, monkeypatch):
    from snodo.core.interfaces import ExecutionError

    _, workspace, _, job_dir = _setup(tmp_path, monkeypatch, job_id="j_executor_fail")
    seen = []
    coder = _ObservingCoder(workspace, job_dir, seen, error=RuntimeError("boom"))

    with pytest.raises(ExecutionError, match="boom"):
        _run_executor(workspace, coder, task_id="task_fail")

    assert len(seen) == 1
    calls = seen[0][1]
    assert len(calls) == 1
    assert calls[0]["role"] == "coder"
    assert calls[0]["model"] == "fake/model-1"
    assert calls[0]["task_ref"] == "task_fail"
    assert read_calls(job_dir) == []


def test_executor_records_inflight_again_for_repair_round(tmp_path, monkeypatch):
    _, workspace, _, job_dir = _setup(tmp_path, monkeypatch, job_id="j_executor_repair")
    seen = []
    coder = _ObservingCoder(workspace, job_dir, seen)

    _run_executor(workspace, coder, task_id="task_exec")
    assert read_calls(job_dir) == []
    _run_executor(workspace, coder, task_id="task_exec_fix_1")

    assert len(seen) == 2
    for observed, expected_task in zip(seen, ["task_exec", "task_exec_fix_1"]):
        calls = observed[1]
        assert len(calls) == 1
        assert calls[0]["role"] == "coder"
        assert calls[0]["model"] == "fake/model-1"
        assert calls[0]["task_ref"] == expected_task
    assert read_calls(job_dir) == []


def test_executor_without_job_id_records_nothing(tmp_path, monkeypatch):
    _, workspace, _, job_dir = _setup(tmp_path, monkeypatch, job_id="j_not_started")
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    seen = []
    coder = _ObservingCoder(workspace, job_dir, seen)

    _run_executor(workspace, coder, task_id="task_no_job")

    assert seen[0][1] == []
    assert read_calls(job_dir) == []
    assert not (job_dir / "inflight.json").exists()


def test_executor_does_not_put_job_id_in_coder_prompt(tmp_path, monkeypatch):
    _, workspace, job_id, job_dir = _setup(tmp_path, monkeypatch, job_id="j_prompt_clean")
    seen = []
    coder = _ObservingCoder(workspace, job_dir, seen)

    _run_executor(workspace, coder, task_id="task_prompt")

    spec = seen[0][0]
    prompt_coder = _PromptCoder(model="fake/model-1", workspace=workspace)
    prompt = prompt_coder._build_prompt(spec)
    assert job_id not in prompt
    assert "Implement feature X" in prompt
