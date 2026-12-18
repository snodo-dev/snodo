"""Validation node branch coverage tests.

FILE: tests/engine/test_loop_validation.py
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from snodo.compiler.models import DisagreementPolicy, Mode, Protocol, Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.engine.loop import GraphBuilder
from snodo.engine.nodes.validation import _pre_execute_warn_briefing
from snodo.engine.nodes import validation


@pytest.fixture
def sample_protocol():
    return Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit", "test"],
                validators=["security"]
            )
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check OWASP Top 10"]
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer"
    )


@pytest.fixture
def sample_task():
    return Task(
        id="task_001",
        spec="Implement feature X"
    )


def test_validate_node_invalid_mode(sample_protocol, sample_task):
    """invalid mode -> is_blocked, halt_type="constraint\""""
    builder = GraphBuilder(sample_protocol)
    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "nonexistent_mode",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }
    result = builder._validate_node(initial_state)
    assert result["is_blocked"] is True
    assert result["halt_type"] == "constraint"
    assert "Invalid mode:" in result["constraint_violations"][0]


def test_validate_node_wf3_empty_validators(sample_task):
    """WF3 empty pre_execute validators -> halt_type="wf3\" + audit"""
    protocol_empty_validators = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit", "test"],
                validators=[]
            )
        ],
        validators=[
            Validator(
                validator_id="dummy",
                validator_type="dummy",
                criteria=["Dummy"]
            )
        ],
        initial_mode="producer"
    )

    mock_audit = MagicMock()
    builder = GraphBuilder(protocol_empty_validators, audit_log=mock_audit)
    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }
    result = builder._validate_node(initial_state)
    assert result["is_blocked"] is True
    assert result["halt_type"] == "wf3"
    assert "WF3 violation" in result["constraint_violations"][0]
    mock_audit.append_event.assert_any_call("wf3_runtime_violation", {
        "task_ref": "task_001",
        "mode": "producer",
        "phase": "pre_execute"
    })


def test_validate_node_escalate_spec_authoring(sample_task):
    """Warn-only ESCALATE from a spec-quality validator routes to spec authoring."""
    # Unanimous policy with a 'warn' result triggers ESCALATE; a judges_spec
    # validator's critique is spec-quality, so it routes to spec authoring.
    protocol = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit", "test"],
                validators=["security"]
            )
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check OWASP Top 10"],
                judges_spec=True,
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer"
    )

    def mock_validator_fn(task, validators, shell_mcp, **kwargs):
        return [ValidatorResult(validator_id="security", severity="warn", justification="Warning justification")]

    mock_audit = MagicMock()
    builder = GraphBuilder(protocol, validator_fn=mock_validator_fn, audit_log=mock_audit)
    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }
    result = builder._validate_node(initial_state)
    # Warn-only ESCALATE now routes to spec authoring instead of blocking
    assert result.get("is_blocked") is False
    assert result.get("needs_spec_authoring") is True
    assert result.get("halt_type") is None or result["halt_type"] != "escalated"
    assert result["pending_disagreement"] is not None
    assert result["pending_disagreement"]["phase"] == "pre_execute"
    mock_audit.append_event.assert_any_call("disagreement_escalated", {
        "op": "disagreement_escalated",
        "phase": "pre_execute",
        "task_ref": "task_001",
        "policy": "unanimous",
    })


def test_validate_node_escalate_audit_includes_plan_context(sample_task):
    protocol = Protocol(
        protocol_id="test_protocol", name="Test Protocol", version="1.0.0",
        modes=[Mode(mode_id="producer", name="Producer", tools=["edit"], validators=["security"])],
        validators=[Validator(validator_id="security", validator_type="security")],
        disagreement_policy="unanimous", initial_mode="producer",
    )
    audit = MagicMock()
    builder = GraphBuilder(
        protocol,
        validator_fn=lambda *args, **kwargs: [ValidatorResult(
            validator_id="security", severity="warn", justification="private detail",
        )],
        audit_log=audit,
    )
    result = builder._validate_node({
        "task": {"id": sample_task.id, "spec": sample_task.spec,
                 "plan_name": "release", "plan_wave": "2"},
        "current_mode": "producer", "iteration": 0, "stage": "validate",
        "validation_results": [], "validation_token": None, "artifacts": [],
        "constraints_passed": True, "constraint_violations": [],
        "policy_decision": None, "is_complete": False, "is_blocked": False,
        "metadata": {},
    })
    assert result["pending_disagreement"] is not None
    audit.append_event.assert_any_call("disagreement_escalated", {
        "op": "disagreement_escalated", "phase": "pre_execute",
        "task_ref": sample_task.id, "policy": "unanimous",
        "plan_name": "release", "plan_wave": "2",
    })


def test_validate_node_escalate_with_blocker_still_blocks(sample_task):
    """Blocker result leads to HALT, not spec authoring."""
    protocol = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit", "test"],
                validators=["security"]
            )
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check OWASP Top 10"]
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer"
    )

    def mock_validator_fn(task, validators, shell_mcp, **kwargs):
        return [ValidatorResult(validator_id="security", severity="blocker", justification="Blocker justification")]

    mock_audit = MagicMock()
    builder = GraphBuilder(protocol, validator_fn=mock_validator_fn, audit_log=mock_audit)
    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }
    result = builder._validate_node(initial_state)
    # Blocker → HALT → is_blocked, halt_type="blocked" (not spec authoring)
    assert result.get("is_blocked") is True
    assert result.get("halt_type") == "blocked"
    assert not result.get("needs_spec_authoring", False)


def test_validate_node_halt_blocker(sample_task):
    """HALT with a blocker-severity result -> halt_type="blocked\""""
    protocol = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit", "test"],
                validators=["security"]
            )
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check OWASP Top 10"]
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer"
    )

    def mock_validator_fn(task, validators, shell_mcp, **kwargs):
        return [ValidatorResult(validator_id="security", severity="blocker", justification="Failed")]

    builder = GraphBuilder(protocol, validator_fn=mock_validator_fn)
    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }
    result = builder._validate_node(initial_state)
    assert result["is_blocked"] is True
    assert result["halt_type"] == "blocked"


def test_execute_node_execution_error(sample_protocol, sample_task):
    """_execute_node: executor_fn raises ExecutionError -> blocks & audits"""
    from snodo.core.interfaces import ExecutionError

    mock_audit = MagicMock()
    def mock_executor(task, token, coder, workspace_mcp, git_mcp, **kwargs):
        raise ExecutionError("Execution failed completely")

    builder = GraphBuilder(sample_protocol, executor_fn=mock_executor, audit_log=mock_audit)

    # Mock token verification to be True
    builder._token_issuer = MagicMock()
    builder._token_issuer.verify_token.return_value = True

    # We must also mock _collect_project_context
    builder._collect_project_context = MagicMock(return_value={})

    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "execute",
        "validation_results": [],
        "validation_token": {"jwt": "valid_token"},
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }

    result = builder._execute_node(initial_state)
    assert result["is_blocked"] is True
    assert result["halt_type"] == "internal_error"
    assert "Execution failed completely" in result["constraint_violations"]
    # Post-validation is skipped, not passed.
    assert result["metadata"]["post_validation"]["outcome"] == "skipped"
    mock_audit.append_event.assert_any_call("execution_failed", {
        "op": "execution_failed",
        "task_ref": sample_task.id,
        "error": "Execution failed completely",
    })


def test_execute_node_success(sample_protocol, sample_task):
    """_execute_node: successful-dispatch path token verified -> artifacts appended -> token consumed/None"""
    mock_audit = MagicMock()
    def mock_executor(task, token, coder, workspace_mcp, git_mcp, **kwargs):
        return ["file1.txt"]

    builder = GraphBuilder(sample_protocol, executor_fn=mock_executor, audit_log=mock_audit)

    builder._token_issuer = MagicMock()
    builder._token_issuer.verify_token.return_value = True
    builder._collect_project_context = MagicMock(return_value={})

    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "execute",
        "validation_results": [],
        "validation_token": {"jwt": "valid_token"},
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }

    result = builder._execute_node(initial_state)
    assert result["is_blocked"] is False
    assert result["validation_token"] is None
    assert "file1.txt" in result["artifacts"]
    mock_audit.append_event.assert_any_call("token_consumed", {
        "op": "token_consumed",
        "task_ref": sample_task.id,
    })
    mock_audit.append_event.assert_any_call("dispatch", {
        "op": "dispatch",
        "task_ref": sample_task.id,
        "token_id": sample_task.id,
        "mode": "producer",
        "coder": "mock",
        "coder_model": None,
        "judging_model": builder._default_model,
        "artifacts_count": 1,
    })


def test_post_validate_node_bypassed(sample_task):
    """_post_validate_node: "no post_execute validators" bypass path"""
    # Create protocol with no post_execute validators (validators empty or not matching)
    protocol = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit"],
                validators=[]
            )
        ],
        validators=[
            Validator(
                validator_id="dummy",
                validator_type="dummy",
                criteria=["criteria"],
                evaluation_phase="pre_execute"
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer"
    )

    mock_audit = MagicMock()
    builder = GraphBuilder(protocol, audit_log=mock_audit)

    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }

    result = builder._post_validate_node(initial_state)
    assert result["is_blocked"] is False
    mock_audit.append_event.assert_any_call("post_validate_bypassed", {
        "task_ref": sample_task.id,
        "mode": "producer",
        "reason": "no_post_execute_validators",
    })


def test_post_validate_node_halt(sample_task):
    """_post_validate_node: HALT path when policy decision is HALT"""
    protocol = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer Mode",
                tools=["edit"],
                validators=["security"]
            )
        ],
        validators=[
            Validator(
                validator_id="security",
                validator_type="security",
                criteria=["Check OWASP Top 10"],
                evaluation_phase="post_execute"
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer"
    )

    def mock_validator_fn(task, validators, shell_mcp, **kwargs):
        return [ValidatorResult(validator_id="security", severity="blocker", justification="Failed post-validation")]

    builder = GraphBuilder(protocol, validator_fn=mock_validator_fn)

    initial_state = {
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
        "stage": "validate",
        "validation_results": [],
        "validation_token": None,
        "artifacts": [],
        "constraints_passed": True,
        "constraint_violations": [],
        "policy_decision": None,
        "is_complete": False,
        "is_blocked": False,
        "metadata": {}
    }

    result = builder._post_validate_node(initial_state)
    assert result["is_blocked"] is True
    assert result["halt_type"] == "blocked"
    assert "Post-execute validation failed" in result["constraint_violations"][0]


def test_post_validate_node_no_verdict_error_halts(sample_task):
    """A judge that could not return a verdict produces an error result and the
    task halts as validator_error — fail-closed (Fixes #278)."""
    protocol = Protocol(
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
                criteria=["Check OWASP Top 10"],
                evaluation_phase="post_execute",
            )
        ],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer",
    )

    def mock_validator_fn(task, validators, shell_mcp, **kwargs):
        return [ValidatorResult(
            validator_id="security",
            severity="blocker",
            justification=(
                "Validator did not return a verdict after 20 turn(s). "
                "Fail-closed."
            ),
            error=True,
        )]

    builder = GraphBuilder(protocol, validator_fn=mock_validator_fn)
    result = builder._post_validate_node({
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer",
        "iteration": 0,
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
    })

    assert result["is_blocked"] is True
    assert result["halt_type"] == "validator_error"


class TestProgressOutput:
    """Node transitions are printed on the normal path; verdicts are verbose-only."""

    def _protocol(self):
        return Protocol(
            protocol_id="test_protocol",
            name="Test Protocol",
            version="1.0.0",
            modes=[
                Mode(
                    mode_id="producer",
                    name="Producer Mode",
                    tools=["edit", "test"],
                    validators=["security"],
                )
            ],
            validators=[
                Validator(
                    validator_id="security",
                    validator_type="security",
                    criteria=["Check OWASP Top 10"],
                )
            ],
            disagreement_policy=DisagreementPolicy.UNANIMOUS,
            initial_mode="producer",
        )

    def _state(self, task_id="task_001"):
        return {
            "task": {"id": task_id, "spec": "Implement feature X"},
            "current_mode": "producer",
            "iteration": 0,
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

    def test_validate_node_prints_transition(self, capsys):
        """Entering validation prints the validator list on the normal path."""
        def mock_validator_fn(task, validators, shell_mcp, **kwargs):
            return [ValidatorResult(validator_id="security", severity="warn",
                                    justification="warn")]

        builder = GraphBuilder(self._protocol(), validator_fn=mock_validator_fn)
        builder._validate_node(self._state())

        out = capsys.readouterr().out
        assert "Validating (pre-execute): security" in out

    def test_validate_node_verdicts_verbose_only(self, capsys):
        """Per-validator pass verdicts are printed only when verbose is set; warnings surface on normal path."""
        def mock_pass_fn(task, validators, shell_mcp, **kwargs):
            result = ValidatorResult(validator_id="security", severity="pass", justification="pass")
            cb = kwargs.get("verdict_cb")
            if cb is not None:
                cb("security", result)
            return [result]

        builder = GraphBuilder(self._protocol(), validator_fn=mock_pass_fn)
        builder._validate_node(self._state())
        out = capsys.readouterr().out
        assert "security: pass" not in out

        builder_verbose = GraphBuilder(self._protocol(), validator_fn=mock_pass_fn, verbose=True)
        builder_verbose._validate_node(self._state())
        out_verbose = capsys.readouterr().out
        assert "security: pass" in out_verbose


class TestExecutionFailureReporting:
    """A failed execution is a nameable halt, never validated, never called a blocker.

    The coder backend failing (``AdapterError`` — a binary missing from PATH, a
    CLI that rejected the arguments, an LLM call that errored) is an
    operator-fixable coder fault: it halts under the raw ``execution_error``
    (canonical ``blocker``) with a config fix target. An engine-level
    ``ExecutionError`` (no file operations, an unexpected adapter bug) remains
    ``internal_error`` (Fixes #195).
    """

    def _protocol(self):
        return Protocol(
            protocol_id="exec_fail",
            name="Exec Fail",
            version="1.0.0",
            modes=[Mode(mode_id="producer", name="Producer", tools=["edit"],
                        validators=["pre", "post"])],
            validators=[
                Validator(validator_id="pre", validator_type="security",
                          evaluation_phase="pre_execute"),
                Validator(validator_id="post", validator_type="quality",
                          evaluation_phase="post_execute"),
            ],
            disagreement_policy=DisagreementPolicy.UNANIMOUS,
            initial_mode="producer",
        )

    def _builder(self, executor_fn, project_root):
        from snodo.infrastructure.tokens import TokenIssuer

        from tests.conftest import TEST_SECRET

        def passing_validator(task, validators, shell_mcp, **kwargs):
            return [ValidatorResult(validator_id=v.validator_id, severity="pass",
                                    justification="ok") for v in validators]

        return GraphBuilder(
            self._protocol(),
            validator_fn=passing_validator,
            executor_fn=executor_fn,
            token_issuer=TokenIssuer(secret=TEST_SECRET, ttl_seconds=3600),
            project_root=str(project_root),
        )

    @staticmethod
    def _state():
        return {
            "task": {"id": "t1", "spec": "do thing"},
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

    def test_execute_failure_is_internal_error_and_skips_post_validation(self, tmp_path):
        """A genuine internal engine fault raises ExecutionError and halts as internal_error."""
        from snodo.core.interfaces import ExecutionError

        def failing_executor(task, token, coder, workspace_mcp, git_mcp, **kwargs):
            raise ExecutionError("unexpected engine internal fault")

        builder = self._builder(failing_executor, tmp_path)
        result = builder.build_graph().compile().invoke(self._state())

        assert result["is_blocked"] is True
        assert result["halt_type"] == "internal_error"

        payload = result["metadata"]["halt_payload"]
        assert payload["raw_halt_type"] == "internal_error"
        assert payload["halt_type"] == "internal_error"
        assert payload["final_decision"] == "internal_error"
        # The failure reason reaches the top-level reason.
        assert payload["reason"] is not None
        assert "unexpected engine internal fault" in payload["reason"]
        # Hint points to internal error
        assert "internal" in payload["hint"]
        # Post-validation was skipped, not passed.
        assert payload["post_validation"]["outcome"] == "skipped"

    def test_no_file_operations_is_blocker_not_internal_error(self, tmp_path):
        """A coder that ran fine and produced no file operations halts as
        no_file_operations (canonical blocker), not internal_error (Fixes #203)."""
        from snodo.core.interfaces import NoFileOperationsError

        def no_op_executor(task, token, coder, workspace_mcp, git_mcp, **kwargs):
            raise NoFileOperationsError("Coder produced no file operations")

        builder = self._builder(no_op_executor, tmp_path)
        result = builder.build_graph().compile().invoke(self._state())

        assert result["is_blocked"] is True
        assert result["halt_type"] == "no_file_operations"

        payload = result["metadata"]["halt_payload"]
        assert payload["raw_halt_type"] == "blocker"
        assert payload["halt_type"] == "blocker"
        assert payload["final_decision"] == "blocker"
        assert payload["status"] == "blocked"
        assert payload["reason"] is not None
        assert "Coder produced no file operations" in payload["reason"]
        # The hint names spec and coder configuration, and not code or internal logs
        assert "Revise the task spec" in payload["hint"]
        assert "coder configuration" in payload["hint"]
        assert "Fix the produced code" not in payload["hint"]
        assert "internal" not in payload["hint"]
        assert "inspect the logs" not in payload["hint"]
        # Post-validation was skipped, not passed.
        assert payload["post_validation"]["outcome"] == "skipped"

    def test_adapter_failure_is_execution_error_not_internal_error(self, tmp_path):
        """A coder backend failure (AdapterError) is a config-fixable blocker,
        not an internal engine error (Fixes #195)."""
        from snodo.coders.base import LLMCallError

        def failing_executor(task, token, coder, workspace_mcp, git_mcp, **kwargs):
            raise LLMCallError(
                'agy run failed (rc=1): Error: invalid model selection '
                '(--model "gemini-3.7-flash")'
            )

        builder = self._builder(failing_executor, tmp_path)
        result = builder.build_graph().compile().invoke(self._state())

        assert result["is_blocked"] is True
        # Raw halt names the coder fault; canonical outcome is an operational halt.
        assert result["halt_type"] == "execution_error"

        payload = result["metadata"]["halt_payload"]
        assert payload["raw_halt_type"] == "environment_error"
        assert payload["halt_type"] == "environment_error"
        assert payload["final_decision"] == "environment_error"
        assert payload["status"] == "blocked"
        # The exact coder error reaches the top-level reason.
        assert payload["reason"] is not None
        assert "invalid model selection" in payload["reason"]
        # The hint names the real cause, not coder configuration (Fixes #301).
        assert "invalid model selection" in payload["hint"]
        assert "coder configuration" not in payload["hint"]
        assert "internal" not in payload["hint"]
        # Post-validation was skipped, not passed.
        assert payload["post_validation"]["outcome"] == "skipped"

    def test_completed_execution_unaffected(self, tmp_path):
        def succeeding_executor(task, token, coder, workspace_mcp, git_mcp, **kwargs):
            return ["src/thing.py"]

        builder = self._builder(succeeding_executor, tmp_path)
        result = builder.build_graph().compile().invoke(self._state())

        assert result["is_blocked"] is False
        assert "src/thing.py" in result["artifacts"]
        assert result["halt_type"] is None


def test_resolved_base_branch_logs_resolution_failure(monkeypatch, caplog):
    def fail_resolution(_project_root):
        raise RuntimeError("base ref unavailable")

    monkeypatch.setattr(validation, "resolve_base_branch", fail_resolution)

    with caplog.at_level("DEBUG", logger=validation.__name__):
        assert validation._resolved_base_branch("/repo") == ""

    assert any(
        record.levelname == "DEBUG" and "base ref unavailable" in record.message
        for record in caplog.records
    )


def test_pre_execute_warn_briefing_includes_warns_but_not_passes_or_blockers():
    results = [
        ValidatorResult(validator_id="security", severity="warn", justification="Escape user input"),
        ValidatorResult(validator_id="architecture", severity="pass", justification="Looks good"),
        ValidatorResult(validator_id="meta", severity="blocker", justification="Must halt"),
    ]
    briefing = _pre_execute_warn_briefing(results)
    assert "PRE-EXECUTE WARNINGS TO ADDRESS IN THIS WORK" in briefing
    assert "security: Escape user input" in briefing
    assert "architecture" not in briefing
    assert "Must halt" not in briefing


def test_pre_execute_warn_briefing_empty_without_warns():
    assert _pre_execute_warn_briefing([
        ValidatorResult(validator_id="security", severity="pass", justification="Clear")
    ]) == ""


def test_coder_memory_summary_delivers_pre_execute_warn():
    loop_state = SimpleNamespace(
        summary="existing summary",
        task=SimpleNamespace(depth=0, prior_failures=[]),
        metadata={"pre_validation": {"outcome": "passed", "validator_results": [
            {"validator_id": "architecture", "severity": "warn", "justification": "Keep the boundary stable"}
        ]}},
    )
    summary = validation.ValidationNodeMixin._coder_memory_summary(loop_state)
    assert "existing summary" in summary
    assert "architecture: Keep the boundary stable" in summary


def test_coder_memory_summary_does_not_duplicate_recovery_evidence():
    loop_state = SimpleNamespace(
        summary="existing recovery evidence",
        task=SimpleNamespace(depth=1, prior_failures=[{"validator_id": "security"}]),
        metadata={"pre_validation": {"outcome": "passed", "validator_results": [
            {"validator_id": "security", "severity": "warn", "justification": "Already in recovery spec"}
        ]}},
    )
    assert validation.ValidationNodeMixin._coder_memory_summary(loop_state) == "existing recovery evidence"


def test_exhausted_validator_fallback_halts_with_last_model_error(sample_task, monkeypatch):
    from snodo.validators import llm_validator as llm_module
    from snodo.validators.llm_validator import LLMValidator

    monkeypatch.setattr(llm_module, "_RETRY_ATTEMPTS", 1)
    protocol = Protocol(
        protocol_id="test_protocol",
        name="Test Protocol",
        version="1.0.0",
        modes=[Mode(
            mode_id="producer", name="Producer Mode", tools=["edit"],
            validators=["security"],
        )],
        validators=[Validator(
            validator_id="security", validator_type="security",
            criteria=["Check OWASP Top 10"], evaluation_phase="post_execute",
        )],
        disagreement_policy=DisagreementPolicy.UNANIMOUS,
        initial_mode="producer",
    )

    def fail(message):
        def completion(**kwargs):
            raise ConnectionError(message)
        return completion

    spec = protocol.validators[0]
    validator = LLMValidator(
        spec, fail("first model failed"), model="validator-a",
        alternatives=[("validator-b", fail("last model failed"))],
    )
    task = Task(id=sample_task.id, spec=sample_task.spec)
    result = validator.evaluate(task)
    assert result.error is True
    assert "(ConnectionError): last model failed" in result.justification

    builder = GraphBuilder(protocol, validator_fn=lambda *args, **kwargs: [result])
    halted = builder._post_validate_node({
        "task": {"id": sample_task.id, "spec": sample_task.spec},
        "current_mode": "producer", "iteration": 0, "stage": "validate",
        "validation_results": [], "validation_token": None, "artifacts": [],
        "constraints_passed": True, "constraint_violations": [],
        "policy_decision": None, "is_complete": False, "is_blocked": False,
        "metadata": {},
    })
    assert halted["halt_type"] == "validator_error"
    assert "(ConnectionError): last model failed" in halted["validation_results"][0]["justification"]


def _change_size_repo(tmp_path):
    import subprocess

    root = tmp_path / "change-size-repo"
    root.mkdir()

    def run(*args):
        return subprocess.run(
            ["git", *args], cwd=str(root), check=True, capture_output=True, text=True
        ).stdout.strip()

    run("init", "-q", "-b", "main")
    run("config", "user.email", "change@example.com")
    run("config", "user.name", "Change Tester")
    (root / "seed.txt").write_text("seed\n")
    run("add", ".")
    run("commit", "-qm", "seed")
    run("checkout", "-qb", "develop")
    (root / "base.txt").write_text("base\n")
    run("add", ".")
    run("commit", "-qm", "develop base")
    fork_sha = run("rev-parse", "HEAD")
    run("checkout", "-qb", "task/t1/change-size")
    (root / "task.txt").write_text("task\n")
    run("add", ".")
    run("commit", "-qm", "task work")
    run("checkout", "develop")
    (root / "later.txt").write_text("later\n")
    run("add", ".")
    run("commit", "-qm", "base moves later")
    run("checkout", "task/t1/change-size")
    return root, fork_sha


@pytest.mark.parametrize("pin_kind", ["branch", "sha"])
def test_change_size_uses_pinned_base_branch_or_commit(
    tmp_path, monkeypatch, sample_protocol, pin_kind
):
    from snodo.tools.git import GitMCP

    root, fork_sha = _change_size_repo(tmp_path)
    monkeypatch.setenv(
        "SNODO_BASE_BRANCH", "develop" if pin_kind == "branch" else fork_sha
    )
    builder = GraphBuilder(
        sample_protocol, git_mcp=GitMCP(str(root)), audit_log=MagicMock()
    )
    size = builder._task_change_size()
    assert size is not None
    assert size["base_sha"] == fork_sha
    assert size["paths"] == ["task.txt"]


def test_change_size_resolver_failure_keeps_todays_fallbacks(
    tmp_path, monkeypatch, sample_protocol
):
    from snodo.tools.git import GitMCP

    root, fork_sha = _change_size_repo(tmp_path)

    def fail_resolution(_root):
        raise RuntimeError("base unavailable")

    monkeypatch.setattr("snodo.engine.loop.resolve_base_branch", fail_resolution)
    builder = GraphBuilder(
        sample_protocol, git_mcp=GitMCP(str(root)), audit_log=MagicMock()
    )
    assert builder._task_change_size() is None
    explicit = builder._task_change_size(fork_sha)
    assert explicit is not None
    assert explicit["base_sha"] == fork_sha
    assert explicit["paths"] == ["task.txt"]
