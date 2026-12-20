"""Tests for QualityValidator and evaluation phases (Task 3.7 + 6.2).

FILE: tests/validators/test_quality.py

Covers:
- QualityValidator: language-agnostic test suite execution
- Auto-detection of test commands
- Tooling config from protocol YAML
- Validator model: evaluation_phase, tooling fields
- Loop: phase-aware validation, post_validate node, quality dispatch
- Protocol: get_validators_by_phase()
"""

import shutil
import os
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from snodo.compiler.models import DisagreementPolicy, Mode, Module, Protocol, Validator
from snodo.core.interfaces import ValidatorResult
from snodo.engine.loop import GraphBuilder, LoopStage, build_protocol_graph
from snodo.validators.quality import (
    NOOP_TEST_COMMAND,
    NO_TESTS_OUTCOME,
    QualityValidator,
)

# === Fixtures ===

def _mock_process(result):
    process = MagicMock(returncode=result.returncode)
    process.communicate.return_value = (result.stdout.encode(), result.stderr.encode())
    return process

@pytest.fixture
def project_dir():
    d = tempfile.mkdtemp()
    # Init git repo
    subprocess.run(["git", "init"], cwd=d, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=d, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=d, capture_output=True, check=True)
    readme = Path(d) / "README.md"
    readme.write_text("test")
    subprocess.run(["git", "add", "."], cwd=d, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=d, capture_output=True, check=True)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def quality_spec():
    """A quality validator spec with tooling config."""
    return Validator(
        validator_id="quality",
        validator_type="quality",
        evaluation_phase="post_execute",
        tooling={"test_command": "pytest -q"},
    )


@pytest.fixture
def quality_spec_no_tooling():
    """A quality validator spec without tooling config."""
    return Validator(
        validator_id="quality",
        validator_type="quality",
        evaluation_phase="post_execute",
    )


@pytest.fixture
def qv(quality_spec, project_dir):
    return QualityValidator(quality_spec, project_dir)


@pytest.fixture
def phased_protocol():
    """Protocol with both pre_execute and post_execute validators."""
    return Protocol(
        protocol_id="phased",
        name="Phased Protocol",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit", "test"],
                validators=["security", "quality"],
            ),
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                evaluation_phase="pre_execute",
                criteria=["Check security"],
            ),
            Validator(
                validator_id="quality",
                validator_type="quality",
                evaluation_phase="post_execute",
                tooling={"test_command": "echo tests pass"},
            ),
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer",
    )


# === Validator Model: evaluation_phase ===

class TestEvaluationPhase:
    def test_default_phase_is_pre_execute(self):
        v = Validator(validator_id="v1", validator_type="security")
        assert v.evaluation_phase == "pre_execute"

    def test_explicit_pre_execute(self):
        v = Validator(validator_id="v1", validator_type="security", evaluation_phase="pre_execute")
        assert v.evaluation_phase == "pre_execute"

    def test_explicit_post_execute(self):
        v = Validator(validator_id="v1", validator_type="quality", evaluation_phase="post_execute")
        assert v.evaluation_phase == "post_execute"

    def test_mode_transition_phase_allowed(self):
        v = Validator(validator_id="v1", validator_type="security", evaluation_phase="mode_transition")
        assert v.evaluation_phase == "mode_transition"

    def test_invalid_phase_rejected(self):
        from pydantic import ValidationError
        with pytest.raises(ValidationError, match="evaluation_phase must be one of"):
            Validator(validator_id="v1", validator_type="security", evaluation_phase="during_review")

    def test_empty_phase_rejected(self):
        from pydantic import ValidationError
        with pytest.raises(ValidationError, match="evaluation_phase must be one of"):
            Validator(validator_id="v1", validator_type="security", evaluation_phase="")

    def test_quality_validator_type_valid(self):
        v = Validator(validator_id="q1", validator_type="quality")
        assert v.validator_type == "quality"

    def test_backward_compat_no_phase_in_dict(self):
        """Validators created from dicts without evaluation_phase still work."""
        v = Validator(**{"validator_id": "v1", "validator_type": "security"})
        assert v.evaluation_phase == "pre_execute"

    def test_yaml_roundtrip_with_phase(self):
        v = Validator(
            validator_id="v1",
            validator_type="quality",
            evaluation_phase="post_execute",
        )
        d = v.model_dump()
        assert d["evaluation_phase"] == "post_execute"
        v2 = Validator(**d)
        assert v2.evaluation_phase == "post_execute"


# === Validator Model: tooling field ===

class TestToolingField:
    def test_tooling_default_empty(self):
        v = Validator(validator_id="v1", validator_type="quality")
        assert v.tooling == {}

    def test_tooling_with_test_command(self):
        v = Validator(
            validator_id="v1",
            validator_type="quality",
            tooling={"test_command": "npm test"},
        )
        assert v.tooling["test_command"] == "npm test"

    def test_tooling_with_timeout(self):
        v = Validator(
            validator_id="v1",
            validator_type="quality",
            tooling={"test_command": "pytest", "timeout": 120},
        )
        assert v.tooling["timeout"] == 120

    def test_tooling_roundtrip(self):
        v = Validator(
            validator_id="v1",
            validator_type="quality",
            tooling={"test_command": "cargo test"},
        )
        d = v.model_dump()
        assert d["tooling"]["test_command"] == "cargo test"
        v2 = Validator(**d)
        assert v2.tooling["test_command"] == "cargo test"

    def test_backward_compat_no_tooling(self):
        """Old protocol dicts without tooling field still work."""
        v = Validator(**{"validator_id": "v1", "validator_type": "security"})
        assert v.tooling == {}


# === Protocol.get_validators_by_phase ===

class TestGetValidatorsByPhase:
    def test_pre_execute_validators(self, phased_protocol):
        pre = phased_protocol.get_validators_by_phase("pre_execute")
        assert len(pre) == 1
        assert pre[0].validator_id == "security"

    def test_post_execute_validators(self, phased_protocol):
        post = phased_protocol.get_validators_by_phase("post_execute")
        assert len(post) == 1
        assert post[0].validator_id == "quality"

    def test_nonexistent_phase_returns_empty(self, phased_protocol):
        result = phased_protocol.get_validators_by_phase("during_review")
        assert result == []

    def test_all_default_phase(self):
        p = Protocol(
            protocol_id="test",
            name="Test",
            modes=[Mode(mode_id="m1", name="M")],
            validators=[
                Validator(validator_id="v1", validator_type="security"),
                Validator(validator_id="v2", validator_type="architecture"),
            ],
            initial_mode="m1",
        )
        pre = p.get_validators_by_phase("pre_execute")
        assert len(pre) == 2
        post = p.get_validators_by_phase("post_execute")
        assert len(post) == 0


# === QualityValidator: test command resolution ===

class TestTestCommandResolution:
    def test_uses_tooling_config(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        assert qv._resolve_test_command() == "pytest -q"

    def test_auto_detect_python(self, quality_spec_no_tooling, project_dir):
        (Path(project_dir) / "pyproject.toml").write_text("[project]\nname='test'\n")
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        assert qv._resolve_test_command() == "pytest"

    def test_auto_detect_node(self, quality_spec_no_tooling, project_dir):
        (Path(project_dir) / "package.json").write_text('{"name": "test"}')
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        assert qv._resolve_test_command() == "npm test"

    def test_auto_detect_rust(self, quality_spec_no_tooling, project_dir):
        (Path(project_dir) / "Cargo.toml").write_text("[package]\nname='test'\n")
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        assert qv._resolve_test_command() == "cargo test"

    def test_auto_detect_go(self, quality_spec_no_tooling, project_dir):
        (Path(project_dir) / "go.mod").write_text("module example.com/test\n")
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        assert qv._resolve_test_command() == "go test ./..."

    def test_auto_detect_makefile(self, quality_spec_no_tooling, project_dir):
        (Path(project_dir) / "Makefile").write_text("test:\n\techo ok\n")
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        assert qv._resolve_test_command() == "make test"

    def test_no_detection_returns_noop_default(self, quality_spec_no_tooling, project_dir):
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        # project_dir has no marker files (only README.md): the shipped no-op
        # default is used so a project can always run its first task.
        assert qv._resolve_test_command() == NOOP_TEST_COMMAND

    def test_shipped_noop_default_defer_to_auto_detect(self, quality_spec_no_tooling, project_dir):
        """The shipped no-op default is 'not configured': a marker file in the
        tree still auto-detects and takes precedence over it."""
        (Path(project_dir) / "pyproject.toml").write_text("[project]\nname='test'\n")
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            tooling={"test_command": NOOP_TEST_COMMAND},
        )
        qv = QualityValidator(spec, project_dir)
        assert qv._resolve_test_command() == "pytest"

    def test_legacy_replace_me_defer_to_auto_detect(self, quality_spec_no_tooling, project_dir):
        """`REPLACE_ME` (shipped by pre-fix greenfield templates) is treated as
        unconfigured: auto-detection still wins, and the no-op default is the
        fallback — the literal never reaches the shell."""
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            tooling={"test_command": "REPLACE_ME"},
        )
        qv = QualityValidator(spec, project_dir)
        assert qv._resolve_test_command() == NOOP_TEST_COMMAND

    def test_tooling_overrides_auto_detect(self, project_dir):
        """Tooling config takes precedence over auto-detection."""
        (Path(project_dir) / "pyproject.toml").write_text("[project]\nname='test'\n")
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            tooling={"test_command": "custom-test-runner"},
        )
        qv = QualityValidator(spec, project_dir)
        assert qv._resolve_test_command() == "custom-test-runner"

    def test_module_tooling_overrides_protocol_tooling(self, project_dir):
        from snodo.core.interfaces import Task
        from snodo.validators.context import ValidatorContext

        protocol = Protocol(
            protocol_id="modules",
            name="Modules",
            modes=[Mode(mode_id="m1", name="M", validators=["quality"])],
            validators=[Validator(validator_id="quality", validator_type="quality")],
            modules=[
                Module(
                    module_id="worker",
                    paths=["worker"],
                    tooling={"test_command": "npm --prefix worker test"},
                ),
            ],
            initial_mode="m1",
        )
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            tooling={"test_command": "make test"},
        )
        context = ValidatorContext(
            task=Task(id="t1", spec="test", module_id="worker"),
            protocol=protocol,
            working_directory=project_dir,
        )

        assert QualityValidator(spec, project_dir)._resolve_test_command(context) == "npm --prefix worker test"

    def test_module_without_tooling_falls_back_to_protocol_tooling(self, project_dir):
        from snodo.core.interfaces import Task
        from snodo.validators.context import ValidatorContext

        protocol = Protocol(
            protocol_id="modules",
            name="Modules",
            modes=[Mode(mode_id="m1", name="M", validators=["quality"])],
            validators=[Validator(validator_id="quality", validator_type="quality")],
            modules=[Module(module_id="worker", paths=["worker"])],
            initial_mode="m1",
        )
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            tooling={"test_command": "make test"},
        )
        context = ValidatorContext(
            task=Task(id="t1", spec="test", module_id="worker"),
            protocol=protocol,
            working_directory=project_dir,
        )

        assert QualityValidator(spec, project_dir)._resolve_test_command(context) == "make test"

    def test_unscoped_task_keeps_protocol_tooling(self, project_dir):
        from snodo.core.interfaces import Task
        from snodo.validators.context import ValidatorContext

        protocol = Protocol(
            protocol_id="modules",
            name="Modules",
            modes=[Mode(mode_id="m1", name="M", validators=["quality"])],
            validators=[Validator(validator_id="quality", validator_type="quality")],
            modules=[
                Module(
                    module_id="worker",
                    paths=["worker"],
                    tooling={"test_command": "npm --prefix worker test"},
                ),
            ],
            initial_mode="m1",
        )
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            tooling={"test_command": "make test"},
        )
        context = ValidatorContext(
            task=Task(id="t1", spec="test"),
            protocol=protocol,
            working_directory=project_dir,
        )

        assert QualityValidator(spec, project_dir)._resolve_test_command(context) == "make test"


# === QualityValidator: evaluate ===

class TestQualityValidatorEvaluate:
    def test_quality_subprocesses_receive_sanitized_environment(
        self, quality_spec, project_dir, monkeypatch
    ):
        from snodo.paths import JOB_CONTEXT_ENV_VARS

        for key in JOB_CONTEXT_ENV_VARS:
            monkeypatch.setenv(key, "job-context")
        monkeypatch.setenv("QUALITY_ENV_SENTINEL", "preserved")
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(returncode=0, stdout="1 passed\n", stderr="")

        with patch("snodo.validators.quality._Popen", return_value=_mock_process(mock_result)) as popen:
            qv.evaluate()
            qv._rerun_failed_tests_on_base(
                "pytest -q", "FAILED tests/test_sample.py::test_it\n", "",
                SimpleNamespace(base_ref="base-sha", audit_log=None),
            )

        assert popen.call_count == 1
        for call in popen.call_args_list:
            env = call.kwargs["env"]
            assert all(key not in env for key in JOB_CONTEXT_ENV_VARS)
            assert env["QUALITY_ENV_SENTINEL"] == "preserved"

    def test_tests_pass(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(returncode=0, stdout="5 passed\n", stderr="")
        with patch.object(qv, "_tracked_worktree_is_clean", return_value=True), patch(
            "snodo.validators.quality._Popen", return_value=_mock_process(mock_result)
        ):
            result = qv.evaluate()
            assert result.severity == "pass"
            assert result.validator_id == "quality"
            assert "passed" in result.justification.lower()
            assert "Command: pytest" in result.justification
            assert "exit code 0" in result.justification
            assert "5 passed" in result.justification

    def test_tracked_dirty_file_prevents_passing_verification(self, quality_spec, project_dir):
        from snodo.infrastructure.audit import AuditLog

        (Path(project_dir) / "README.md").write_text("modified")
        audit = AuditLog(str(Path(project_dir) / "audit.log"))
        context = SimpleNamespace(
            audit_log=audit, task_id="", job_id="", working_directory=project_dir
        )
        qv = QualityValidator(quality_spec, project_dir)
        result = qv.evaluate(context)

        assert result.severity == "blocker"
        assert "tracked files were dirty" in result.justification
        event = audit.get_history("verification_executed")[0]
        assert event.data["outcome"] == "fail"
        assert event.data["commit"] == qv._resolve_commit_hash()

    def test_head_change_during_run_prevents_pass_and_untracked_is_ignored(
        self, quality_spec, project_dir
    ):
        from snodo.infrastructure.audit import AuditLog

        root = Path(project_dir)
        audit = AuditLog(str(root / "audit.log"))
        context = SimpleNamespace(
            audit_log=audit, task_id="", job_id="", working_directory=project_dir
        )
        qv = QualityValidator(quality_spec, project_dir)
        observed = []

        def commit_hash():
            # First call is the recorded starting commit; subsequent calls
            # model a commit made while the test command is running.
            observed.append(True)
            return "before" if len(observed) == 1 else "after"

        (root / "test-artifact.tmp").write_text("generated")
        with patch.object(qv, "_tracked_worktree_is_clean", return_value=True), patch.object(
            qv, "_resolve_commit_hash", side_effect=commit_hash
        ), patch(
            "snodo.validators.quality._Popen",
            return_value=_mock_process(MagicMock(returncode=0, stdout="5 passed\n", stderr="")),
        ):
            result = qv.evaluate(context)

        assert result.severity == "blocker"
        assert "HEAD changed during the test run" in result.justification
        event = audit.get_history("verification_executed")[0]
        assert event.data["commit"] == "before"
        assert event.data["outcome"] == "fail"

    def test_tests_fail_is_blocker(self, quality_spec, project_dir):
        """Test failures are blockers (NOT downgraded to warn)."""
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(returncode=1, stdout="2 failed, 3 passed\n", stderr="")
        with patch("snodo.validators.quality.subprocess.run", return_value=mock_result):
            result = qv.evaluate()
            assert result.severity == "blocker"
            assert "failed" in result.justification.lower()

    def test_base_failure_is_named_and_cannot_route_to_recovery(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(returncode=1, stdout="FAILED tests/test_shared.py::test_race\n", stderr="")
        with patch("snodo.validators.quality.subprocess.run", return_value=mock_result), \
             patch.object(qv, "_rerun_failed_tests_on_base", return_value=True):
            result = qv.evaluate(SimpleNamespace(base_ref="base-sha", working_directory=""))

        assert result.severity == "blocker"
        assert result.error is True
        assert "predates the task" in result.justification
        assert "not routed to task recovery" in result.justification

    def test_baseline_pass_does_not_clear_possible_flake(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(returncode=1, stdout="FAILED tests/test_shared.py::test_race\n", stderr="")
        with patch("snodo.validators.quality.subprocess.run", return_value=mock_result), \
             patch.object(qv, "_rerun_failed_tests_on_base", return_value=False):
            result = qv.evaluate(SimpleNamespace(base_ref="base-sha", working_directory=""))

        assert result.severity == "blocker"
        assert result.error is False
        assert "does not clear" in result.justification

    def test_baseline_rerun_uses_only_failed_pytest_nodes(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        added = MagicMock(returncode=0, stderr="")
        baseline = MagicMock(returncode=1, stdout="1 failed\n", stderr="")
        removed = MagicMock(returncode=0)
        context = SimpleNamespace(base_ref="base-sha", audit_log=None)
        with patch("snodo.validators.quality.subprocess.run", side_effect=[added, baseline, removed]) as run:
            result = qv._rerun_failed_tests_on_base(
                "pytest -q", "FAILED tests/test_shared.py::test_race\n", "", context
            )

        assert result is True
        assert run.call_args_list[1].args[0] == "pytest -q tests/test_shared.py::test_race"

    def test_non_pytest_gate_compares_and_caches_base_failure(self, project_dir):
        from snodo.validators import quality as quality_module

        command = "make gate"
        quality_module._BASELINE_RESULTS.clear()
        spec = Validator(validator_id="quality", validator_type="quality", tooling={"test_command": command})
        qv = QualityValidator(spec, project_dir)
        context = SimpleNamespace(base_ref="base-nonpytest", audit_log=None)
        responses = [
            MagicMock(returncode=0, stdout="", stderr=""),  # git common dir
            MagicMock(returncode=0, stdout="", stderr=""),  # worktree add
            MagicMock(returncode=1, stdout="FAIL: version cutoff check\n", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),  # worktree remove
            MagicMock(returncode=0, stdout="", stderr=""),  # cached lookup
            MagicMock(returncode=0, stdout="", stderr=""),  # cached lookup
        ]
        with patch("snodo.validators.quality.subprocess.run", side_effect=responses) as run:
            same = qv._rerun_failed_tests_on_base(command, "FAIL: version cutoff check\n", "", context)
            same_again = qv._rerun_failed_tests_on_base(command, "FAIL: version cutoff check\n", "", context)
            different = qv._rerun_failed_tests_on_base(command, "FAIL: another check\n", "", context)

        assert same is True
        assert same_again is True
        assert different == "red-different"
        assert sum(call.kwargs.get("shell", False) for call in run.call_args_list) == 1

    def test_non_pytest_base_pass_does_not_clear_failure(self, project_dir):
        from snodo.validators import quality as quality_module

        command = "make gate -- unique-pass"
        quality_module._BASELINE_RESULTS.clear()
        spec = Validator(validator_id="quality", validator_type="quality", tooling={"test_command": command})
        qv = QualityValidator(spec, project_dir)
        context = SimpleNamespace(base_ref="base-passing-gate", audit_log=None)
        responses = [
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
            MagicMock(returncode=0, stdout="all clear\n", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
        ]
        with patch("snodo.validators.quality.subprocess.run", side_effect=responses):
            result = qv._rerun_failed_tests_on_base(
                command, "FAIL: task regression\n", "", context
            )

        assert result is False

    def test_command_not_found_is_operational_error(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        with patch("snodo.validators.quality._Popen", side_effect=FileNotFoundError):
            result = qv.evaluate()
            assert result.error is True
            assert result.severity == "blocker"
            assert "not found" in result.justification.lower()

    def test_timeout_is_operational_error(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        with patch(
            "snodo.validators.quality._Popen",
            side_effect=subprocess.TimeoutExpired(cmd="pytest", timeout=300),
        ):
            result = qv.evaluate()
            assert result.error is True
            assert result.severity == "blocker"
            assert "timed out" in result.justification

    def test_timeout_preserves_output_and_kills_process_group(self, project_dir):
        from snodo.infrastructure.audit import AuditLog

        child_pid_file = Path(project_dir) / "child.pid"
        script = (
            "import subprocess, sys, time; "
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
            f"open({str(child_pid_file)!r}, 'w').write(str(child.pid)); "
            "print('gate reached slow step', flush=True); time.sleep(30)"
        )
        spec = Validator(
            validator_id="quality", validator_type="quality",
            tooling={"test_command": f"python -c {shlex.quote(script)}", "timeout": 0.3},
        )
        audit = AuditLog(str(Path(project_dir) / "audit.log"))
        result = QualityValidator(spec, project_dir).evaluate(SimpleNamespace(audit_log=audit))

        assert result.error is True
        assert result.severity == "blocker"
        assert "gate reached slow step" in result.justification
        assert "timed out" in result.justification
        event = audit.get_history("verification_executed")[0]
        assert event.data["outcome"] == "error"
        assert "gate reached slow step" in event.data["output_tail"]
        assert "Timeout after 0.3s" in event.data["output_tail"]
        child_pid = int(child_pid_file.read_text())
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                break

            # A killed orphan can remain in the process table as a zombie until
            # its new parent reaps it. That is not a live child process and is
            # not evidence that the command escaped the process-group kill.
            state = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(child_pid)],
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
            if not state or state.startswith("Z"):
                break
            time.sleep(0.05)
        else:
            pytest.fail(
                f"Process group was not killed: grandchild {child_pid} "
                f"was still running after 5s (ps state: {state!r})"
            )

    def test_no_test_command_runs_noop_and_records_no_tests(self, quality_spec_no_tooling, project_dir):
        """When no test command can be determined, the shipped no-op default
        runs: the task proceeds (severity pass) and the result is flagged
        skipped — no tests were executed, so nothing claims a pass."""
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        result = qv.evaluate()
        assert result.severity == "pass"
        assert result.skipped is True
        assert result.error is False
        assert "Tests passed" not in result.justification
        assert "No tests executed" in result.justification

    def test_noop_records_no_tests_audit_outcome(self, quality_spec_no_tooling, project_dir):
        """An ungated run records outcome 'no_tests' in the audit trail — never
        a pass — so operators and the cloud can tell a real pass from a run
        that executed no tests."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.validators.context import ValidatorContext

        log_path = Path(project_dir) / "audit.log"
        audit_log = AuditLog(str(log_path))

        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        ctx = ValidatorContext(
            task=Task(id="t1", spec="test"),
            working_directory=str(project_dir),
            audit_log=audit_log,
        )

        res = qv.evaluate(ctx)
        assert res.severity == "pass"
        assert res.skipped is True

        events = audit_log.get_history("verification_executed")
        assert len(events) == 1
        ev = events[0]
        assert ev.data["outcome"] == NO_TESTS_OUTCOME
        assert ev.data["command"] == NOOP_TEST_COMMAND
        assert ev.data["returncode"] == 0
        assert ev.data["outcome"] != "pass"

    def test_noop_runs_real_command_and_exits_zero(self, quality_spec_no_tooling, project_dir):
        """The shipped no-op is a real POSIX shell command: running it prints a
        notice and exits zero, so auto-detection/CLI precedence aside, an
        unconfigured project always has a command that runs and succeeds."""
        qv = QualityValidator(quality_spec_no_tooling, project_dir)
        result = qv.evaluate()
        assert result.severity == "pass"
        # The notice is surfaced so the default is never silent.
        assert result.justification and "No tests executed" in result.justification

    def test_exit_127_command_not_found_is_operational_error(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(
            returncode=127, stdout="", stderr="/bin/sh: pytest: command not found\n",
        )
        with patch("snodo.validators.quality._Popen", return_value=_mock_process(mock_result)):
            result = qv.evaluate()
            assert result.error is True
            assert result.severity == "blocker"
            assert "not found" in result.justification.lower()
            assert "command not found" in result.justification.lower()

    def test_exit_126_not_executable_is_operational_error(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(
            returncode=126, stdout="", stderr="/bin/sh: pytest: Permission denied\n",
        )
        with patch("snodo.validators.quality._Popen", return_value=_mock_process(mock_result)):
            result = qv.evaluate()
            assert result.error is True
            assert result.severity == "blocker"
            assert "not executable" in result.justification.lower()

    def test_custom_timeout_from_tooling(self, project_dir):
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            tooling={"test_command": "echo ok", "timeout": 60},
        )
        qv = QualityValidator(spec, project_dir)
        assert qv._get_timeout() == 60.0

    def test_default_timeout(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        assert qv._get_timeout() == 300.0

    def test_stderr_used_when_no_stdout(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(returncode=1, stdout="", stderr="Error: compilation failed\n")
        with patch("snodo.validators.quality._Popen", return_value=_mock_process(mock_result)):
            result = qv.evaluate()
            assert result.severity == "blocker"
            assert "compilation failed" in result.justification


class TestOutputTail:
    def test_keeps_ruff_location_before_long_source_excerpt(self, qv):
        output = "src/example.py:12:8: F401 `unused` imported but unused\n" + "source excerpt\n" * 200

        tail = qv._output_tail(output, "")

        assert "src/example.py:12:8: F401" in tail
        assert len(tail) <= 1500

    def test_keeps_fail_line_before_many_summary_lines(self, qv):
        output = "FAIL: file-length check exceeded limit\n" + "summary line\n" * 200

        assert "FAIL: file-length check exceeded limit" in qv._output_tail(output, "")

    def test_keeps_pytest_failed_node_before_stderr_warnings(self, qv):
        stdout = "FAILED tests/x.py::test_y - assertion failed\n" + "passed\n" * 100
        stderr = "warning: noisy warning\n" * 100

        tail = qv._output_tail(stdout, stderr)

        assert "FAILED tests/x.py::test_y - assertion failed" in tail
        assert "warning: noisy warning" in tail

    def test_short_output_is_unchanged(self, qv):
        assert qv._output_tail("short output", "") == "short output"

    def test_audit_cap_keeps_failure_lines_first(self, qv):
        audit = MagicMock()
        tail = qv._output_tail(
            "src/example.py:12:8: F401 unused\nFAIL: check failed\n" + "context\n" * 300,
            "",
        )

        qv._audit_verification(
            SimpleNamespace(audit_log=audit), "pytest", "commit", 1, "fail", tail,
        )

        event = audit.append_event.call_args.args[1]
        assert len(event["output_tail"]) <= 400
        assert event["output_tail"].startswith("src/example.py:12:8: F401 unused\nFAIL: check failed")


class TestExtractSummary:
    def test_last_line(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        assert qv._extract_summary("line1\nline2\nline3") == "line3"

    def test_empty_returns_no_output(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        assert qv._extract_summary("") == "no output"
        assert qv._extract_summary("   ") == "no output"

    def test_truncates_long_lines(self, quality_spec, project_dir):
        qv = QualityValidator(quality_spec, project_dir)
        long_line = "x" * 300
        assert len(qv._extract_summary(long_line)) == 200


# === Loop Phase-Aware Validation ===

class TestLoopPhases:
    def test_graph_has_post_validate_node(self, phased_protocol, project_dir):
        builder = GraphBuilder(phased_protocol)
        graph = builder.build_graph()
        assert "post_validate" in graph.nodes

    def test_pre_execute_filters_validators(self, phased_protocol, project_dir):
        """validate node only runs pre_execute validators."""
        call_log = []

        def tracking_validator(task, validators, shell_mcp, current_mode="", **kwargs):
            call_log.append([v.validator_id for v in validators])
            return [
                ValidatorResult(validator_id=v.validator_id, severity="pass", justification="stub")
                for v in validators
            ]

        builder = GraphBuilder(
            phased_protocol,
            validator_fn=tracking_validator,
        )

        state = {
            "task": {"id": "t1", "spec": "test"},
            "current_mode": "producer",
            "iteration": 1,
            "stage": "governance",
            "validation_results": [],
            "validation_token": None,
            "artifacts": [],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": False,
            "metadata": {},
        }

        builder._validate_node(state)
        # Only pre_execute validator (security) should be passed
        assert call_log[0] == ["security"]

    def test_post_validate_runs_post_execute_validators(self, phased_protocol, project_dir):
        """post_validate node runs post_execute validators."""
        call_log = []

        def tracking_validator(task, validators, shell_mcp, current_mode="", **kwargs):
            call_log.append([v.validator_id for v in validators])
            return [
                ValidatorResult(validator_id=v.validator_id, severity="pass", justification="stub")
                for v in validators
            ]

        builder = GraphBuilder(
            phased_protocol,
            validator_fn=tracking_validator,
        )

        state = {
            "task": {"id": "t1", "spec": "test"},
            "current_mode": "producer",
            "iteration": 1,
            "stage": "execute",
            "validation_results": [
                {"validator_id": "security", "severity": "pass", "justification": "ok"},
            ],
            "validation_token": {
                "task_id": "t1",
                "signatures": ["security"],
                "timestamp": "now",
            },
            "artifacts": ["src/hello.py"],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": False,
            "metadata": {},
        }

        result = builder._post_validate_node(state)
        # Quality validator (post_execute) should be passed
        assert call_log[0] == ["quality"]
        # Results merged
        assert len(result["validation_results"]) == 2

    def test_post_validate_blocker_blocks(self, phased_protocol, project_dir):
        """post_validate with blocker result blocks execution."""
        def blocker_validator(task, validators, shell_mcp, current_mode="", **kwargs):
            return [
                ValidatorResult(validator_id=v.validator_id, severity="blocker", justification="quality failed")
                for v in validators
            ]

        builder = GraphBuilder(
            phased_protocol,
            validator_fn=blocker_validator,
        )

        state = {
            "task": {"id": "t1", "spec": "test"},
            "current_mode": "producer",
            "iteration": 1,
            "stage": "execute",
            "validation_results": [],
            "validation_token": {
                "task_id": "t1",
                "signatures": ["security"],
                "timestamp": "now",
            },
            "artifacts": [],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": False,
            "metadata": {},
        }

        result = builder._post_validate_node(state)
        assert result["is_blocked"] is True
        assert any("Post-execute" in v for v in result["constraint_violations"])

    def test_post_validate_no_validators_passes_through(self, project_dir):
        """If no post_execute validators, post_validate is a pass-through."""
        protocol = Protocol(
            protocol_id="pre_only",
            name="Pre Only",
            modes=[
                Mode(mode_id="m1", name="M", validators=["v1"]),
            ],
            validators=[
                Validator(validator_id="v1", validator_type="security",
                          evaluation_phase="pre_execute"),
            ],
            initial_mode="m1",
        )

        builder = GraphBuilder(protocol)
        state = {
            "task": {"id": "t1", "spec": "test"},
            "current_mode": "m1",
            "iteration": 1,
            "stage": "execute",
            "validation_results": [],
            "validation_token": None,
            "artifacts": [],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": False,
            "metadata": {},
        }

        result = builder._post_validate_node(state)
        assert result["is_blocked"] is False

    def test_route_after_post_validation_proceed(self, phased_protocol):
        builder = GraphBuilder(phased_protocol)
        state = {
            "task": {"id": "t1", "spec": "test"},
            "current_mode": "producer",
            "iteration": 1,
            "stage": "validate",
            "validation_results": [],
            "validation_token": None,
            "artifacts": [],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": False,
            "metadata": {},
        }
        assert builder._route_after_post_validation(state) == "move_next"

    def test_route_after_post_validation_blocked(self, phased_protocol):
        builder = GraphBuilder(phased_protocol)
        state = {
            "task": {"id": "t1", "spec": "test"},
            "current_mode": "producer",
            "iteration": 1,
            "stage": "validate",
            "validation_results": [],
            "validation_token": None,
            "artifacts": [],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": True,
            "metadata": {},
        }
        assert builder._route_after_post_validation(state) == "blocked"

    def test_end_to_end_phased_execution(self, phased_protocol, project_dir):
        """Full loop with both pre and post validators.

        Uses a custom validator_fn that returns pass for LLM-backed
        validators (security) so the unanimous policy proceeds.
        """
        def _all_pass(task, validators, shell_mcp, current_mode="", **kwargs):
            results = []
            for v in validators:
                if v.validator_type == "quality" and shell_mcp:
                    # Let quality validator run normally (echo tests pass)
                    from snodo.validators.quality import QualityValidator
                    # Validate the isolated fixture, not the test runner's
                    # checkout. The mock coder's edits are committed as task
                    # output before the post-execution verification phase.
                    subprocess.run(
                        ["git", "add", "-A"], cwd=project_dir, check=True,
                        capture_output=True,
                    )
                    subprocess.run(
                        ["git", "commit", "-m", "mock task output"],
                        cwd=project_dir, check=True, capture_output=True,
                    )
                    qv = QualityValidator(validator_spec=v, working_directory=project_dir)
                    results.append(qv.evaluate())
                else:
                    results.append(ValidatorResult(
                        validator_id=v.validator_id, severity="pass",
                        justification="mock pass"))
            return results

        graph = build_protocol_graph(
            phased_protocol,
            project_root=project_dir,
            use_mock_coder=True,
            validator_fn=_all_pass,
        )
        compiled = graph.compile()

        initial_state = {
            "task": {"id": "t1", "spec": "test task"},
            "current_mode": "producer",
            "iteration": 0,
            "stage": "governance",
            "validation_results": [],
            "validation_token": None,
            "artifacts": [],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": False,
            "metadata": {},
        }

        result = compiled.invoke(initial_state)
        # Post-execution validation commits the mock output before verifying,
        # so this exercises the clean, stable verification path.
        assert result["stage"] == LoopStage.COMPLETE.value
        assert result["is_blocked"] is False

    def test_backward_compat_protocol_without_phases(self, project_dir):
        """Old-style protocol without evaluation_phase still works."""
        protocol = Protocol(
            protocol_id="old",
            name="Old Protocol",
            modes=[
                Mode(mode_id="m1", name="M", validators=["v1"]),
            ],
            validators=[
                Validator(validator_id="v1", validator_type="security"),
            ],
            initial_mode="m1",
        )

        # All validators default to pre_execute
        assert protocol.validators[0].evaluation_phase == "pre_execute"

        graph = build_protocol_graph(
            protocol,
            project_root=project_dir,
            use_mock_coder=True,
        )
        compiled = graph.compile()

        result = compiled.invoke({
            "task": {"id": "t1", "spec": "test"},
            "current_mode": "m1",
            "iteration": 0,
            "stage": "governance",
            "validation_results": [],
            "validation_token": None,
            "artifacts": [],
            "constraints_passed": True,
            "constraint_violations": [],
            "policy_decision": None,
            "is_complete": False,
            "is_blocked": False,
            "metadata": {},
        })
        # No-criteria validator now returns warn → policy escalates → blocked
        assert result["stage"] == LoopStage.BLOCKED.value


# === Loop: Quality Validator Dispatch ===

class TestQualityDispatch:
    """Tests for quality validator dispatch in _default_validator."""

    def test_quality_type_dispatches_to_quality_validator(self, project_dir):
        """validator_type: quality should use QualityValidator, not stub."""
        protocol = Protocol(
            protocol_id="test",
            name="Test",
            modes=[Mode(mode_id="m1", name="M", validators=["quality"])],
            validators=[
                Validator(
                    validator_id="quality",
                    validator_type="quality",
                    evaluation_phase="post_execute",
                    tooling={"test_command": "echo ok"},
                ),
            ],
            initial_mode="m1",
        )
        from snodo.tools.workspace import WorkspaceMCP
        builder = GraphBuilder(
            protocol,
            workspace_mcp=WorkspaceMCP(project_dir),
        )
        from snodo.core.interfaces import Task
        task = Task(id="t1", spec="test")
        validators = [protocol.get_validator("quality")]

        with patch("snodo.validators.quality.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="ok\n", stderr="")
            results = builder._default_validator(task, validators, None)

        assert len(results) == 1
        assert results[0].validator_id == "quality"
        assert results[0].severity == "pass"
        # Should NOT contain "Stub" — real QualityValidator was used
        assert "Stub" not in results[0].justification

    def test_quality_test_failure_is_blocker_not_warn(self, project_dir):
        """Test failures from quality validator stay as blockers."""
        protocol = Protocol(
            protocol_id="test",
            name="Test",
            modes=[Mode(mode_id="m1", name="M", validators=["quality"])],
            validators=[
                Validator(
                    validator_id="quality",
                    validator_type="quality",
                    evaluation_phase="post_execute",
                    tooling={"test_command": "pytest"},
                ),
            ],
            initial_mode="m1",
        )
        from snodo.tools.workspace import WorkspaceMCP
        builder = GraphBuilder(
            protocol,
            workspace_mcp=WorkspaceMCP(project_dir),
        )
        from snodo.core.interfaces import Task
        task = Task(id="t1", spec="test")
        validators = [protocol.get_validator("quality")]

        with patch("snodo.validators.quality.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="2 failed\n", stderr="")
            results = builder._default_validator(task, validators, None)

        assert results[0].severity == "blocker"

    def test_security_type_not_dispatched_as_quality(self, project_dir):
        """validator_type: security should NOT use QualityValidator."""
        protocol = Protocol(
            protocol_id="test",
            name="Test",
            modes=[Mode(mode_id="m1", name="M", validators=["sec"])],
            validators=[
                Validator(
                    validator_id="sec",
                    validator_type="security",
                    evaluation_phase="pre_execute",
                ),
            ],
            initial_mode="m1",
        )
        builder = GraphBuilder(protocol)
        from snodo.core.interfaces import Task
        task = Task(id="t1", spec="test")
        validators = [protocol.get_validator("sec")]

        results = builder._default_validator(task, validators, None)

        assert len(results) == 1
        assert results[0].severity == "warn"
        assert "No criteria" in results[0].justification

    def test_quality_validator_gets_workspace_root(self, project_dir):
        """QualityValidator receives workspace root via context."""
        from snodo.tools.workspace import WorkspaceMCP
        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            evaluation_phase="post_execute",
            tooling={"test_command": "echo ok"},
        )
        protocol = Protocol(
            protocol_id="test",
            name="Test",
            modes=[Mode(mode_id="m1", name="M", validators=["quality"])],
            validators=[spec],
            initial_mode="m1",
        )

        workspace = WorkspaceMCP(project_dir)
        builder = GraphBuilder(protocol, workspace_mcp=workspace)
        from snodo.core.interfaces import Task
        task = Task(id="t1", spec="test")

        # Registry dispatch uses the real class — verify through result
        with patch("snodo.validators.quality.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="ok\n", stderr="")
            results = builder._default_validator(task, [spec], None)

        assert len(results) == 1
        assert results[0].severity == "pass"
        assert "Stub" not in results[0].justification

    def test_quality_validator_records_verification_executed_audit_event(self, project_dir):
        """QualityValidator appends a verification_executed audit event."""
        from snodo.core.interfaces import Task
        from snodo.infrastructure.audit import AuditLog
        from snodo.validators.context import ValidatorContext

        log_path = Path(project_dir) / "audit.log"
        audit_log = AuditLog(str(log_path))

        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            evaluation_phase="post_execute",
            tooling={"test_command": "echo 'all tests pass'"},
        )
        qv = QualityValidator(spec, project_dir)
        ctx = ValidatorContext(
            task=Task(id="t1", spec="test"),
            working_directory=str(project_dir),
            audit_log=audit_log,
        )

        res = qv.evaluate(ctx)
        assert res.severity == "pass"

        events = audit_log.get_history("verification_executed")
        assert len(events) == 1
        ev = events[0]
        assert ev.event_type == "verification_executed"
        assert ev.data["command"] == "echo 'all tests pass'"
        assert ev.data["outcome"] == "pass"
        assert ev.data["returncode"] == 0
        assert ev.data["validator_id"] == "quality"
        assert "commit" in ev.data

    def test_no_cwd_relative_audit_fallback(self, project_dir, tmp_path, monkeypatch):
        """Without an explicit audit log in context, no event is written and
        nothing is resolved from the current working directory (Fixes #65).

        The code under test is not always the project under test: a cwd-relative
        get_audit_log() (default .snodo/audit.log) can point at an unrelated
        repository — under pytest -n auto concurrent workers then append to that
        file simultaneously, corrupt the hash chain, and break the next run.
        """
        from snodo.core.interfaces import Task
        from snodo.validators.context import ValidatorContext

        # Run from an arbitrary cwd (a stand-in for "some other repository").
        monkeypatch.chdir(tmp_path)

        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            evaluation_phase="post_execute",
            tooling={"test_command": "echo 'all tests pass'"},
        )
        qv = QualityValidator(spec, str(project_dir))
        ctx = ValidatorContext(
            task=Task(id="t1", spec="test"),
            working_directory=str(project_dir),
            # audit_log deliberately absent — the validator must not resolve
            # one from cwd.
        )

        assert qv.evaluate(ctx).severity == "pass"

        # No audit file may appear at the cwd-relative default path.
        assert not (tmp_path / ".snodo" / "audit.log").exists()
        assert not (tmp_path / ".snodo").exists()

    def test_quality_validator_with_severity_cap_downgrades_to_warn(self, project_dir):
        """QualityValidator with severity_cap=warn downgrades failure to warn (§4.1)."""
        from snodo.compiler.models import Severity
        from snodo.validators.runner import run_validators
        from snodo.core.interfaces import Task

        spec = Validator(
            validator_id="quality",
            validator_type="quality",
            evaluation_phase="post_execute",
            severity_cap=Severity.WARN,
            tooling={"test_command": "exit 2"},
        )
        protocol = MagicMock()
        protocol.get_mode.return_value = MagicMock(
            name="producer", tools=[], transitions={}, validators=["quality"]
        )

        results, cap_originals = run_validators(
            protocol=protocol,
            validators=[spec],
            task=Task(id="t1", spec="test"),
            phase="post_execute",
            completion_fn=None,
            validator_config=MagicMock(max_tokens=1500, max_tool_turns=6),
            current_mode="producer",
            workspace_mcp=MagicMock(project_root=str(project_dir)),
        )

        assert len(results) == 1
        assert results[0].severity == "warn"
        assert cap_originals.get("quality") == "blocker"


class TestGateInfrastructureFaults:
    """Environment faults are validator errors, not code verdicts."""

    @staticmethod
    def _evaluate_with_output(quality_spec, project_dir, returncode, stdout, stderr=""):
        qv = QualityValidator(quality_spec, project_dir)
        mock_result = MagicMock(returncode=returncode, stdout=stdout, stderr=stderr)
        with patch(
            "snodo.validators.quality._Popen", return_value=_mock_process(mock_result)
        ):
            return qv.evaluate()

    def test_ssh_exit_255_is_connection_error(self, quality_spec, project_dir):
        result = self._evaluate_with_output(
            quality_spec, project_dir, 255, "", "ssh: connect to host gate.example port 22: Connection refused\n"
        )
        assert result.severity == "blocker"
        assert result.error is True
        assert "connection to the gate host" in result.justification

    def test_connection_timed_out_phrase_is_connection_error(self, quality_spec, project_dir):
        result = self._evaluate_with_output(
            quality_spec, project_dir, 1, "ssh: connect to host gate.example port 22: Connection timed out\n"
        )
        assert result.severity == "blocker"
        assert result.error is True
        assert "connection to the gate host" in result.justification

    def test_disk_full_is_operational_error(self, quality_spec, project_dir):
        result = self._evaluate_with_output(
            quality_spec, project_dir, 1,
            "OSError: [Errno 28] No space left on device\n",
        )
        assert result.severity == "blocker"
        assert result.error is True
        assert "disk full" in result.justification

    def test_git_index_lock_collision_is_operational_error(self, quality_spec, project_dir):
        result = self._evaluate_with_output(
            quality_spec, project_dir, 128,
            "fatal: Unable to create '/tmp/repo/.git/index.lock': File exists.\n",
        )
        assert result.severity == "blocker"
        assert result.error is True
        assert "git lock" in result.justification

    def test_provider_quota_text_is_operational_error(self, quality_spec, project_dir):
        result = self._evaluate_with_output(
            quality_spec, project_dir, 1,
            "Error: You exceeded your current quota, please check your plan and billing details.\n",
        )
        assert result.severity == "blocker"
        assert result.error is True
        assert "provider quota" in result.justification

    def test_provider_usage_limit_text_is_operational_error(self, quality_spec, project_dir):
        result = self._evaluate_with_output(
            quality_spec, project_dir, 1,
            "provider error: usage limit reached for this account\n",
        )
        assert result.severity == "blocker"
        assert result.error is True
        assert "provider quota" in result.justification

    def test_normal_failing_test_mentioning_lock_is_still_code_verdict(
        self, quality_spec, project_dir
    ):
        result = self._evaluate_with_output(
            quality_spec, project_dir, 1,
            "FAILED tests/test_lock_recovery.py::test_lock_timeout - AssertionError\n1 failed\n",
        )
        assert result.severity == "blocker"
        assert result.error is False
        assert "Tests failed" in result.justification
        assert "infrastructure fault" not in result.justification.lower()
