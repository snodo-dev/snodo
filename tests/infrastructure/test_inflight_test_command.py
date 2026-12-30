"""The live view shows a running test command as an in-flight check entry."""

from __future__ import annotations

import shlex
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from snodo.compiler.models import Validator
from snodo.infrastructure.inflight_calls import begin_call, end_call, read_calls
from snodo.infrastructure.inflight_load import count_inflight_by_model
from snodo.validators.quality import QualityValidator


def _init_git_project(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=root, capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=root, capture_output=True, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=root, capture_output=True, check=True,
    )
    (root / "README.md").write_text("test\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=root, capture_output=True, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"], cwd=root, capture_output=True, check=True,
    )


def _job_setup(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    _init_git_project(tmp_path)
    job_id = "j_inflight_test_command"
    job_dir = tmp_path / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    return tmp_path, job_dir


def _validator(project: Path, command: str, timeout: float | None = None) -> QualityValidator:
    tooling: dict = {"test_command": command}
    if timeout is not None:
        tooling["timeout"] = timeout
    spec = Validator(
        validator_id="quality",
        validator_type="quality",
        evaluation_phase="post_execute",
        tooling=tooling,
    )
    return QualityValidator(spec, str(project))


def _context(project: Path, task_ref: str = "1.1_task"):
    return SimpleNamespace(
        task_id=task_ref,
        job_id="",
        working_directory=str(project),
        audit_log=None,
    )


def _blocking_command(project: Path, task_ref: str = "1.1_task") -> tuple[str, Path, Path]:
    """A real short command that starts, records readiness and waits for release."""
    script = project / "wait_for_release.py"
    script.write_text(
        "import pathlib, time\n"
        "pathlib.Path('started').write_text('')\n"
        "deadline = time.time() + 10\n"
        "while not pathlib.Path('release').exists() and time.time() < deadline:\n"
        "    time.sleep(0.01)\n",
        encoding="utf-8",
    )
    command = f"{shlex.quote(sys.executable)} {shlex.quote(script.name)}"
    return command, project / "started", project / "release"


def _run_while_running(validator: QualityValidator, context, started: Path, release: Path):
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
    return thread, result, errors, release


def test_entry_is_present_while_command_runs_and_has_five_fields(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    command, started, release = _blocking_command(project)
    validator = _validator(project, command)

    thread, result, errors, release = _run_while_running(
        validator, _context(project), started, release,
    )
    try:
        calls = read_calls(job_dir)
        assert len(calls) == 1
        entry = calls[0]
        assert set(entry) == {"id", "role", "model", "task_ref", "started_at"}
        assert isinstance(entry["id"], str) and entry["id"]
        assert entry["role"] == "validator:quality"
        assert entry["model"] == ""
        assert entry["task_ref"] == "1.1_task"
        parsed = datetime.fromisoformat(entry["started_at"])
        assert parsed.tzinfo == timezone.utc
        stored = (job_dir / "inflight.json").read_text(encoding="utf-8")
        assert command not in stored
        assert str(project) not in stored
    finally:
        release.write_text("", encoding="utf-8")
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert not errors
    assert result["value"].severity == "pass"
    assert read_calls(job_dir) == []


def test_plan_combined_work_check_uses_the_plan_as_the_task(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    command, started, release = _blocking_command(project)
    validator = _validator(project, command)

    thread, result, errors, release = _run_while_running(
        validator, _context(project, task_ref="my-plan"), started, release,
    )
    try:
        calls = read_calls(job_dir)
        assert len(calls) == 1
        assert calls[0]["role"] == "validator:quality"
        assert calls[0]["model"] == ""
        assert calls[0]["task_ref"] == "my-plan"
        assert set(calls[0]) == {"id", "role", "model", "task_ref", "started_at"}
    finally:
        release.write_text("", encoding="utf-8")
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert not errors
    assert result["value"].severity == "pass"
    assert read_calls(job_dir) == []


def test_no_entry_after_command_succeeds(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    validator = _validator(project, "echo ok")

    result = validator.evaluate(_context(project))

    assert result.severity == "pass"
    assert read_calls(job_dir) == []


def test_no_entry_after_command_fails(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    validator = _validator(project, "echo failed; exit 7")

    result = validator.evaluate(_context(project))

    assert result.severity == "blocker"
    assert read_calls(job_dir) == []


def test_no_entry_after_command_runs_out_of_time(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    validator = _validator(project, "sleep 5", timeout=0.2)

    result = validator.evaluate(_context(project))

    assert result.severity == "blocker"
    assert getattr(result, "error", False) is True
    assert read_calls(job_dir) == []


def test_no_entry_after_command_is_stopped(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    validator = _validator(project, "true")

    class StoppedProcess:
        pid = 1

        def communicate(self, timeout=None):
            raise KeyboardInterrupt

        def kill(self):
            pass

    monkeypatch.setattr(
        "snodo.validators.quality._Popen", lambda *args, **kwargs: StoppedProcess()
    )
    try:
        validator.evaluate(_context(project))
    except KeyboardInterrupt:
        pass
    else:  # pragma: no cover - the fake process interrupts the check
        raise AssertionError("expected KeyboardInterrupt")
    assert read_calls(job_dir) == []


def test_count_for_a_model_does_not_change(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    begin_call(job_dir, "coder-call", "coder", "model-a", "1.1_task")
    command, started, release = _blocking_command(project)
    validator = _validator(project, command)

    before = count_inflight_by_model(project, ["model-a"])
    thread, result, errors, release = _run_while_running(
        validator, _context(project), started, release,
    )
    try:
        assert len(read_calls(job_dir)) == 2
        assert count_inflight_by_model(project, ["model-a"]) == before == {"model-a": 1}
    finally:
        release.write_text("", encoding="utf-8")
        thread.join(timeout=15)
        assert not thread.is_alive()
        end_call(job_dir, "coder-call")
    assert not errors
    assert result["value"].severity == "pass"
    assert read_calls(job_dir) == []


def test_without_a_job_folder_nothing_is_written(tmp_path, monkeypatch):
    _init_git_project(tmp_path)
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", "j_missing")
    validator = _validator(tmp_path, "echo ok")

    result = validator.evaluate(_context(tmp_path))

    assert result.severity == "pass"
    assert not (tmp_path / ".snodo").exists()


def test_fault_while_writing_entry_does_not_change_the_check(tmp_path, monkeypatch):
    project, job_dir = _job_setup(tmp_path, monkeypatch)
    import snodo.infrastructure.inflight_calls as inflight_calls

    def fail_begin(*args, **kwargs):
        raise RuntimeError("inflight store unavailable")

    monkeypatch.setattr(inflight_calls, "begin_call", fail_begin)
    validator = _validator(project, "echo ok")

    result = validator.evaluate(_context(project))

    assert result.severity == "pass"
    assert read_calls(job_dir) == []
    assert not (job_dir / "inflight.json").exists()
