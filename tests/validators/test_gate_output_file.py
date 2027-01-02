"""Failed quality output is retained locally, privately and only on failure."""

import shlex
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from snodo.compiler.models import Validator
from snodo.validators import gate_output_file
from snodo.validators.quality import QualityValidator


@pytest.fixture
def job(tmp_path, monkeypatch):
    directory = tmp_path / ".snodo" / "jobs" / "job1"
    directory.mkdir(parents=True)
    monkeypatch.setattr(gate_output_file, "job_dir_for", lambda job_id: directory if job_id == "job1" else None)
    return directory


def run_check(tmp_path, check="quality", depth=0, command=None, job_id="job1"):
    spec = Validator(validator_id=check, validator_type="quality", evaluation_phase="post_execute")
    validator = QualityValidator(spec, str(tmp_path))
    audit = Mock()
    context = SimpleNamespace(job_id=job_id, task=SimpleNamespace(depth=depth), audit_log=audit)
    if command is None:
        command = f'{shlex.quote(sys.executable)} -c "import sys; print(\'start\'); print(\'end\', file=sys.stderr); sys.exit(1)"'
    result = validator._run_command(command, 10, context)
    return result, audit


def output_path(tmp_path, result):
    line = result.justification.splitlines()[-1]
    assert line.startswith("Full output: ")
    return tmp_path / line.removeprefix("Full output: ")


def test_failure_saves_private_output_without_auditing_full_file(tmp_path, job):
    result, audit = run_check(tmp_path)
    path = output_path(tmp_path, result)
    assert path.parent == job
    assert path.read_bytes() == b"start\nend\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert "Full output:" not in str(audit.append_event.call_args_list)


def test_pass_does_not_save(tmp_path, job):
    result, _ = run_check(tmp_path, command="true")
    assert result.severity == "pass"
    assert not list(job.glob("quality-*.log"))


def test_large_output_is_bounded(tmp_path, job):
    data = b"A" * gate_output_file.MAX_OUTPUT_BYTES + b"END"
    context = SimpleNamespace(job_id="job1", task=SimpleNamespace(depth=0))
    path = tmp_path / gate_output_file.save_gate_output(context, "quality", data, b"")
    saved = path.read_bytes()
    assert len(saved) == gate_output_file.MAX_OUTPUT_BYTES
    assert saved.startswith(b"A" * 100) and saved.endswith(b"END")
    assert b"output omitted" in saved


def test_checks_and_rounds_have_distinct_files(tmp_path, job):
    paths = []
    for check in ("quality", "lint"):
        for depth in (0, 1):
            result, _ = run_check(tmp_path, check=check, depth=depth)
            path = output_path(tmp_path, result)
            assert f"{check}-round-{depth + 1}-" in path.name
            paths.append(path)
    assert len(set(paths)) == 4
    assert all(path.exists() for path in paths)


def test_no_job_folder_changes_nothing(tmp_path, job, monkeypatch):
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    result, _ = run_check(tmp_path, job_id="missing")
    assert result.severity == "blocker"
    assert "Full output:" not in result.justification
    assert not list(job.glob("quality-*.log"))


def test_unwritable_folder_changes_nothing(tmp_path, job, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("denied")
    monkeypatch.setattr(gate_output_file.tempfile, "mkstemp", denied)
    result, _ = run_check(tmp_path)
    assert result.severity == "blocker"
    assert "Full output:" not in result.justification
    assert not list(job.glob("quality-*.log"))


def test_timeout_saves_partial_output(tmp_path, job):
    command = f'{shlex.quote(sys.executable)} -u -c "import time; print(\'partial\'); time.sleep(10)"'
    spec = Validator(validator_id="quality", validator_type="quality", evaluation_phase="post_execute")
    context = SimpleNamespace(job_id="job1", task=SimpleNamespace(depth=0))
    result = QualityValidator(spec, str(tmp_path))._run_command(command, 0.5, context)
    assert result.error
    assert b"partial" in output_path(tmp_path, result).read_bytes()
