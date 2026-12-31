"""The acceptance check is not started when the test command broke.

A test command that timed out or could not be found is an operational error:
with an operational error of one check no verdict of another one counts, so
asking a model for acceptance changes nothing and only holds the queue. When
the tests ran (whether they failed or passed) acceptance still runs.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from snodo.compiler.models import DisagreementPolicy, Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.engine.policy import PolicyAction, PolicyEvaluator
from snodo.validators.runner import classify_outcome, run_validators


def _validator(validator_id, validator_type, *, evaluation_phase="post_execute"):
    return Validator(
        validator_id=validator_id,
        validator_type=validator_type,
        evaluation_phase=evaluation_phase,
        criteria=["judge the produced work"],
        tools=["read_file"],
    )


def _run(quality_result):
    dispatched = []
    verdicts = []
    narration = []

    def dispatch(validator, context, registry):
        dispatched.append(validator.validator_id)
        if validator.validator_id == "quality":
            return quality_result
        if validator.validator_id == "acceptance":
            return ValidatorResult(
                validator_id="acceptance",
                severity="pass",
                justification="all criteria met",
            )
        raise AssertionError(f"unexpected validator {validator.validator_id}")

    protocol = MagicMock()
    protocol.get_mode.return_value = MagicMock(
        name="producer", tools=[], transitions={}, validators=[]
    )
    validators = [
        _validator("quality", "quality"),
        _validator("acceptance", "acceptance"),
    ]
    results, cap_originals = run_validators(
        protocol=protocol,
        validators=validators,
        task=Task(id="t1", spec="Acceptance criteria:\n1. the feature exists"),
        phase="post_execute",
        default_model="default/model",
        validator_config=SimpleNamespace(
            max_tokens=1000,
            max_tool_turns=3,
            reasoning_effort=None,
            fallback=[],
            timeout_seconds=30,
        ),
        workspace_mcp=MagicMock(),
        git_mcp=MagicMock(),
        current_mode="producer",
        artifacts=["src/feature.py"],
        dispatch_fn=dispatch,
        progress_cb=narration.append,
        verdict_cb=lambda vid, result: verdicts.append((vid, result)),
    )
    return results, cap_originals, dispatched, verdicts, narration


def _assert_skipped_with_validator_error(quality_result, expected_reason):
    results, cap_originals, dispatched, verdicts, narration = _run(quality_result)

    assert dispatched == ["quality"]
    assert cap_originals == {}
    assert [result.validator_id for result in results] == ["quality", "acceptance"]
    assert results[0].error is True
    assert results[1].error is True
    assert results[1].severity == "blocker"

    decision = PolicyEvaluator().evaluate(
        results, DisagreementPolicy.UNANIMOUS, "post_execute"
    )
    assert decision.action == PolicyAction.HALT
    assert decision.total_count == 2
    assert classify_outcome(results, decision) == "validator_error"

    assert [vid for vid, _ in verdicts] == ["quality"]
    skip_lines = [line for line in narration if "acceptance" in line]
    assert len(skip_lines) == 1
    assert "\n" not in skip_lines[0]
    assert "skipped" in skip_lines[0]
    assert "not started" in skip_lines[0]
    assert "operational error" in skip_lines[0]
    assert expected_reason in skip_lines[0]


def test_timeout_skips_acceptance_and_ticket_is_validator_error():
    _assert_skipped_with_validator_error(
        ValidatorResult(
            validator_id="quality",
            severity="blocker",
            justification="Test command timed out after 600s: 'pytest'.",
            error=True,
        ),
        "timed out after 600s",
    )


def test_missing_test_command_skips_acceptance_and_ticket_is_validator_error():
    _assert_skipped_with_validator_error(
        ValidatorResult(
            validator_id="quality",
            severity="blocker",
            justification="Test command not found: 'pytest'.",
            error=True,
        ),
        "Test command not found",
    )


def test_failing_tests_still_run_acceptance():
    results, _, dispatched, verdicts, _ = _run(
        ValidatorResult(
            validator_id="quality",
            severity="blocker",
            justification="Tests failed (exit 1). Output:\nFAILED tests/test_feature.py",
        )
    )

    assert dispatched == ["quality", "acceptance"]
    assert [result.validator_id for result in results] == ["quality", "acceptance"]
    assert results[1].severity == "pass"
    assert results[1].justification == "all criteria met"
    assert [vid for vid, _ in verdicts] == ["quality", "acceptance"]


def test_passing_tests_still_run_acceptance():
    results, _, dispatched, verdicts, _ = _run(
        ValidatorResult(
            validator_id="quality",
            severity="pass",
            justification="Tests passed: 1 passed",
        )
    )

    assert dispatched == ["quality", "acceptance"]
    assert [result.validator_id for result in results] == ["quality", "acceptance"]
    assert results[0].severity == "pass"
    assert results[1].severity == "pass"
    assert results[1].justification == "all criteria met"
    assert [vid for vid, _ in verdicts] == ["quality", "acceptance"]
