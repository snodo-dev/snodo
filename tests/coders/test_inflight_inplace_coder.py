"""Tests for in-flight tracking of in-place coder runs."""

import subprocess

import pytest

from snodo.coders.base import InPlaceCoderAdapter
from snodo.core.interfaces import CodeArtifact, TaskSpec
from snodo.infrastructure.inflight_calls import read_calls


def _git_workspace(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    (path / "README.md").write_text("# workspace\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)
    return path


def _job_dir(project_root, job_id):
    job = project_root / ".snodo" / "jobs" / job_id
    job.mkdir(parents=True, exist_ok=True)
    return job


class _ObservingCoder(InPlaceCoderAdapter):
    coder_name = "fake-inplace"
    model = "fake/model-1"

    def __init__(self, workspace, job_dir, seen, error=None):
        self._workspace = workspace
        self._job_dir = job_dir
        self._seen = seen
        self._error = error

    def _implement_in_place(self, spec):
        self._seen.append(read_calls(self._job_dir))
        if self._error is not None:
            raise self._error
        (self._workspace / "produced.py").write_text("x = 1\n")
        return CodeArtifact(files=[])


def test_inplace_run_appears_in_inflight_store_while_running(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    workspace = _git_workspace(project_root / "workspace")
    job_id = "j_inflight_ok"
    task_id = "2.2_calls_from_inplace_coder"
    job = _job_dir(project_root, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(project_root))

    seen = []
    coder = _ObservingCoder(workspace, job, seen)
    spec = TaskSpec(
        description="Implement feature",
        constraints=[],
        project_context={"job_id": job_id, "task_id": task_id},
    )
    artifact = coder.implement(spec)

    assert artifact is not None
    assert len(seen[0]) == 1
    entry = seen[0][0]
    assert entry["role"] == "coder"
    assert entry["model"] == "fake/model-1"
    assert entry["task_ref"] == task_id
    assert read_calls(job) == []


def test_inplace_run_clears_inflight_call_when_coder_raises(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    workspace = _git_workspace(project_root / "workspace")
    job_id = "j_inflight_error"
    task_id = "task_error"
    job = _job_dir(project_root, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(project_root))

    seen = []
    coder = _ObservingCoder(workspace, job, seen, error=RuntimeError("boom"))
    spec = TaskSpec(
        description="Fail",
        constraints=[],
        project_context={"job_id": job_id, "task_id": task_id},
    )
    with pytest.raises(RuntimeError, match="boom"):
        coder.implement(spec)

    assert len(seen[0]) == 1
    assert seen[0][0]["role"] == "coder"
    assert seen[0][0]["model"] == "fake/model-1"
    assert seen[0][0]["task_ref"] == task_id
    assert read_calls(job) == []


def test_inplace_run_without_resolvable_job_folder_completes(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    workspace = _git_workspace(project_root / "workspace")
    monkeypatch.delenv("SNODO_PROJECT_ROOT", raising=False)

    coder = _ObservingCoder(workspace, project_root, [])
    spec = TaskSpec(
        description="No job folder",
        constraints=[],
        project_context={"job_id": "j_missing", "task_id": "task_none"},
    )
    artifact = coder.implement(spec)
    assert artifact is not None


def test_tracking_skipped_when_job_folder_is_inside_workspace_snodo(tmp_path, monkeypatch):
    workspace = _git_workspace(tmp_path / "root")
    job_id = "j_same_root"
    job = _job_dir(workspace, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(workspace))

    seen = []
    coder = _ObservingCoder(workspace, job, seen)
    spec = TaskSpec(
        description="Same root",
        constraints=[],
        project_context={"job_id": job_id, "task_id": "task_same"},
    )
    artifact = coder.implement(spec)

    assert artifact is not None
    assert seen == [[]]
    assert read_calls(job) == []


def test_inplace_run_uses_snodo_job_id_without_context_job_id(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    workspace = _git_workspace(project_root / "workspace")
    job_id = "j_inflight_env"
    task_id = "task_env"
    job = _job_dir(project_root, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(project_root))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    seen = []
    coder = _ObservingCoder(workspace, job, seen)
    spec = TaskSpec(
        description="Implement feature",
        constraints=[],
        project_context={"task_id": task_id},
    )
    artifact = coder.implement(spec)

    assert artifact is not None
    assert len(seen[0]) == 1
    assert seen[0][0]["role"] == "coder"
    assert seen[0][0]["model"] == "fake/model-1"
    assert seen[0][0]["task_ref"] == task_id
    assert read_calls(job) == []


def test_missing_job_folder_logs_one_debug_line(tmp_path, monkeypatch, caplog):
    import logging

    project_root = tmp_path / "project"
    workspace = _git_workspace(project_root / "workspace")
    job_id = "j_missing_folder"
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(project_root))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    coder = _ObservingCoder(workspace, project_root, [])
    spec = TaskSpec(
        description="No job folder",
        constraints=[],
        project_context={"task_id": "task_missing"},
    )
    with caplog.at_level(logging.DEBUG, logger="snodo.coders.base"):
        artifact = coder.implement(spec)

    assert artifact is not None
    messages = [r.getMessage() for r in caplog.records if r.name == "snodo.coders.base"]
    assert len(messages) == 1
    assert job_id in messages[0]
    assert "\n" not in messages[0]


def test_inflight_store_failure_does_not_disturb_coder(tmp_path, monkeypatch, caplog):
    import logging

    project_root = tmp_path / "project"
    workspace = _git_workspace(project_root / "workspace")
    job_id = "j_store_failure"
    job = _job_dir(project_root, job_id)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(project_root))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)

    def fail_job_dir(_job_id):
        raise RuntimeError("store unavailable")

    monkeypatch.setattr(
        "snodo.infrastructure.inflight_calls.job_dir_for", fail_job_dir
    )
    seen = []
    coder = _ObservingCoder(workspace, job, seen)
    spec = TaskSpec(
        description="Store failure",
        constraints=[],
        project_context={"task_id": "task_fail_store"},
    )
    with caplog.at_level(logging.DEBUG, logger="snodo.coders.base"):
        artifact = coder.implement(spec)

    assert artifact is not None
    assert seen == [[]]
    messages = [r.getMessage() for r in caplog.records if r.name == "snodo.coders.base"]
    assert len(messages) == 1
    assert "store unavailable" in messages[0]
