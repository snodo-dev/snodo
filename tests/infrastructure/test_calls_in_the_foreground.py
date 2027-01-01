"""A plan run in a terminal shows its running calls with its tickets."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from snodo.coders.base import InPlaceCoderAdapter
from snodo.compiler.models import Validator
from snodo.core.interfaces import CodeArtifact, TaskSpec
from snodo.infrastructure import cloud_liveness
from snodo.infrastructure.inflight_calls import read_calls
from snodo.infrastructure.usage_tracker import UsageTracker
from snodo.validators.quality import QualityValidator


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _write_task_state(
    root: Path, task_id: str, *, status: str = "running", pid=None,
    started_at: float | None = None,
) -> Path:
    task_dir = root / ".snodo" / "tasks" / task_id
    _write_json(task_dir / "state.json", {
        "task_id": task_id,
        "status": status,
        "started_at": time.time() if started_at is None else started_at,
        "pid": os.getpid() if pid is None else pid,
        "usage": [],
    })
    return task_dir


def _write_job_state(root: Path, job_id: str) -> Path:
    job_dir = root / ".snodo" / "jobs" / job_id
    _write_json(job_dir / "state.json", {
        "job_id": job_id,
        "status": "running",
        "started_at": time.time(),
        "pid": os.getpid(),
        "usage": [],
    })
    return job_dir


def _write_inflight(store: Path, call_id: str, task_ref: str) -> None:
    (store / "inflight.json").write_text(json.dumps({
        call_id: {
            "role": "coder", "model": "m", "task_ref": task_ref,
            "started_at": time.time(),
        },
    }), encoding="utf-8")


def _snapshot(root: Path, tmp_path: Path, session_id: str = "sess_fg_calls"):
    home = tmp_path / "home"
    try:
        original = cloud_liveness.resolve_home
        cloud_liveness.resolve_home = lambda: home
        return cloud_liveness.build_liveness_snapshot(session_id, str(root))
    finally:
        cloud_liveness.resolve_home = original


def _call_kwargs(call_id: str, task_id: str, role: str = "coder"):
    return {
        "litellm_call_id": call_id,
        "model": "test-model",
        "metadata": {"role": role, "task_id": task_id},
    }


def _response():
    return SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5)
    )


def test_foreground_model_call_appears_and_disappears(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    ticket = "1.1_model_call"
    task_dir = _write_task_state(tmp_path, ticket)

    tracker = UsageTracker()
    kwargs = _call_kwargs("call-fg-model", ticket)
    tracker.log_pre_api_call("test-model", [], kwargs)

    assert [c["id"] for c in read_calls(task_dir)] == ["call-fg-model"]
    snapshot = _snapshot(tmp_path, tmp_path)
    assert snapshot is not None
    assert [c["id"] for c in snapshot["calls"]] == ["call-fg-model"]
    assert set(snapshot["calls"][0]) == {
        "id", "role", "model", "task_ref", "started_at",
    }

    tracker.log_success_event(kwargs, _response(), 1.0, 1.5)

    assert read_calls(task_dir) == []
    snapshot = _snapshot(tmp_path, tmp_path)
    assert snapshot is not None
    assert snapshot["calls"] == []


def _init_git_workspace(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    (path / ".gitignore").write_text(".snodo/\n", encoding="utf-8")
    (path / "README.md").write_text("# workspace\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=path, check=True)


class _ObservingCoder(InPlaceCoderAdapter):
    coder_name = "fake-inplace"
    model = "fake/model-1"

    def __init__(self, workspace, store, seen):
        self._workspace = workspace
        self._store = store
        self._seen = seen

    def _implement_in_place(self, spec):
        self._seen.append(read_calls(self._store))
        (self._workspace / "produced.py").write_text("x = 1\n", encoding="utf-8")
        return CodeArtifact(files=[])


def test_foreground_coder_appears_and_disappears_without_mutation_error(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    _init_git_workspace(tmp_path)
    ticket = "1.2_foreground_coder"
    task_dir = _write_task_state(tmp_path, ticket)

    seen = []
    coder = _ObservingCoder(tmp_path, task_dir, seen)
    spec = TaskSpec(
        description="Implement foreground feature",
        constraints=[],
        project_context={"task_id": ticket},
    )
    artifact = coder.implement(spec)

    assert artifact is not None
    assert len(seen[0]) == 1
    assert seen[0][0]["role"] == "coder"
    assert seen[0][0]["model"] == "fake/model-1"
    assert seen[0][0]["task_ref"] == ticket
    assert read_calls(task_dir) == []

    snapshot = _snapshot(tmp_path, tmp_path)
    assert snapshot is not None
    assert snapshot["calls"] == []


def test_foreground_test_command_appears_and_disappears(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    _init_git_workspace(tmp_path)
    ticket = "1.3_foreground_tests"
    task_dir = _write_task_state(tmp_path, ticket)

    script = tmp_path / "wait_for_release.py"
    script.write_text(
        "import pathlib, time\n"
        "pathlib.Path('started').write_text('')\n"
        "deadline = time.time() + 10\n"
        "while not pathlib.Path('release').exists() and time.time() < deadline:\n"
        "    time.sleep(0.01)\n",
        encoding="utf-8",
    )
    command = f"{shlex.quote(sys.executable)} {shlex.quote(script.name)}"
    spec = Validator(
        validator_id="quality",
        validator_type="quality",
        evaluation_phase="post_execute",
        tooling={"test_command": command},
    )
    validator = QualityValidator(spec, str(tmp_path))
    started = tmp_path / "started"
    release = tmp_path / "release"
    context = SimpleNamespace(
        task_id=ticket,
        job_id="",
        working_directory=str(tmp_path),
        audit_log=None,
    )
    result = {}
    errors = []

    def run():
        try:
            result["value"] = validator.evaluate(context)
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    limit = time.time() + 10
    while not started.exists() and thread.is_alive() and time.time() < limit:
        time.sleep(0.01)
    assert started.exists(), "test command did not start"
    try:
        calls = read_calls(task_dir)
        assert len(calls) == 1
        assert calls[0]["role"] == "validator:quality"
        assert calls[0]["task_ref"] == ticket
        assert set(calls[0]) == {
            "id", "role", "model", "task_ref", "started_at",
        }
    finally:
        release.write_text("", encoding="utf-8")
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert not errors
    assert result["value"].severity == "pass"
    assert read_calls(task_dir) == []


def test_recovery_round_call_belongs_to_its_ticket(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    ticket = "1.4_recovery"
    recovery = f"{ticket}_fix_1"
    task_dir = _write_task_state(tmp_path, ticket)

    tracker = UsageTracker()
    kwargs = _call_kwargs("call-recovery", recovery)
    tracker.log_pre_api_call("test-model", [], kwargs)

    assert not (tmp_path / ".snodo" / "tasks" / recovery).exists()
    assert [c["id"] for c in read_calls(task_dir)] == ["call-recovery"]
    snapshot = _snapshot(tmp_path, tmp_path)
    assert snapshot is not None
    assert len(snapshot["calls"]) == 1
    assert snapshot["calls"][0]["task_ref"] == ticket

    tracker.log_success_event(kwargs, _response(), 1.0, 1.5)
    assert read_calls(task_dir) == []


def test_ended_ticket_and_dead_process_show_no_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    now = time.time()
    live = _write_task_state(tmp_path, "2.1_live", started_at=now)
    ended = _write_task_state(tmp_path, "2.2_ended", status="completed", started_at=now)
    dead = _write_task_state(
        tmp_path, "2.3_dead", pid=999_999_999, started_at=now - 3600,
    )
    _write_inflight(ended, "ended-call", "2.2_ended")
    _write_inflight(dead, "dead-call", "2.3_dead")
    old = now - 3600
    os.utime(dead / "state.json", (old, old))

    snapshot = _snapshot(tmp_path, tmp_path)
    assert snapshot is not None
    assert snapshot["calls"] == []
    assert read_calls(live) == []


def test_unknown_id_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    _write_task_state(tmp_path, "1.1_known")

    tracker = UsageTracker()
    for task_id in ("1.9_unknown", "../escape"):
        kwargs = _call_kwargs(f"call-{task_id}", task_id)
        tracker.log_pre_api_call("test-model", [], kwargs)
        tracker.log_success_event(kwargs, _response(), 1.0, 1.5)

    tasks_dir = tmp_path / ".snodo" / "tasks"
    assert [entry.name for entry in tasks_dir.iterdir()] == ["1.1_known"]


def test_run_with_a_job_uses_the_job_store_as_before(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    job_id = "j_foreground_compare"
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    job_dir = _write_job_state(tmp_path, job_id)
    ticket = "3.1_job_ticket"
    task_dir = _write_task_state(tmp_path, ticket)

    tracker = UsageTracker()
    kwargs = _call_kwargs("job-call", ticket)
    tracker.log_pre_api_call("test-model", [], kwargs)

    assert [c["id"] for c in read_calls(job_dir)] == ["job-call"]
    assert read_calls(task_dir) == []
    snapshot = _snapshot(tmp_path, tmp_path)
    assert snapshot is not None
    assert [c["id"] for c in snapshot["calls"]] == ["job-call"]
    assert snapshot["calls"][0]["role"] == "coder"
    assert snapshot["calls"][0]["model"] == "test-model"
    assert snapshot["calls"][0]["task_ref"] == ticket

    tracker.log_success_event(kwargs, _response(), 1.0, 1.5)
    assert read_calls(job_dir) == []
    snapshot = _snapshot(tmp_path, tmp_path)
    assert snapshot is not None
    assert snapshot["calls"] == []
