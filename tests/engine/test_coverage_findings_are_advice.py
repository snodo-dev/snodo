"""Coverage-accountability findings are advice, not policy votes."""

from unittest.mock import MagicMock

import pytest

from snodo.compiler.models import (
    DisagreementPolicy,
    Mode,
    Protocol,
    Validator,
)
from snodo.core.interfaces import ValidatorResult
from snodo.engine.loop import GraphBuilder
from snodo.engine.policy import PolicyAction, PolicyEvaluator


_POLICIES = [
    DisagreementPolicy.UNANIMOUS,
    DisagreementPolicy.MAJORITY,
    DisagreementPolicy.QUORUM,
    DisagreementPolicy.ANY,
]


def _result(validator_id: str, severity: str, **kwargs) -> ValidatorResult:
    return ValidatorResult(
        validator_id=validator_id,
        severity=severity,
        justification=f"{validator_id}: {severity}",
        **kwargs,
    )


def _findings(count: int = 5) -> list[ValidatorResult]:
    return [
        _result("coverage_accountability", "warn")
        for _ in range(count)
    ]


def _evaluate(results, policy):
    return PolicyEvaluator().evaluate(results, policy, phase="post_execute")


@pytest.mark.parametrize("policy", _POLICIES)
def test_two_passes_with_five_findings_proceed_without_changing_the_vote(policy):
    results = [
        _result("quality", "pass"),
        _result("acceptance", "pass"),
        *_findings(),
    ]

    decision = _evaluate(results, policy)

    assert decision.action == PolicyAction.PROCEED_WITH_LOG
    assert decision.consensus_achieved
    assert (
        decision.pass_count,
        decision.warn_count,
        decision.blocker_count,
        decision.total_count,
        decision.advisory_count,
    ) == (2, 0, 0, 2, 5)
    assert "5 non-voting coverage_accountability finding(s)" in decision.justification


@pytest.mark.parametrize("policy", _POLICIES)
def test_real_warning_still_withholds_approval_with_findings(policy):
    real_results = [
        _result("quality", "pass"),
        _result("acceptance", "warn"),
    ]
    baseline = _evaluate(real_results, policy)

    decision = _evaluate([*real_results, *_findings()], policy)

    assert decision.action == baseline.action
    assert decision.consensus_achieved == baseline.consensus_achieved
    assert (
        decision.pass_count,
        decision.warn_count,
        decision.total_count,
        decision.advisory_count,
    ) == (1, 1, 2, 5)


@pytest.mark.parametrize("policy", _POLICIES)
def test_blocker_still_halts_with_findings(policy):
    real_results = [
        _result("quality", "pass"),
        _result("acceptance", "blocker"),
    ]

    decision = _evaluate([*real_results, *_findings()], policy)

    assert decision.action == PolicyAction.HALT
    assert not decision.consensus_achieved
    assert (
        decision.pass_count,
        decision.warn_count,
        decision.blocker_count,
        decision.total_count,
        decision.advisory_count,
    ) == (1, 0, 1, 2, 5)


def test_operational_error_still_halts_with_findings():
    results = [
        _result("quality", "blocker", error=True),
        *_findings(),
    ]

    decision = _evaluate(results, DisagreementPolicy.ANY)

    assert decision.action == PolicyAction.HALT
    assert decision.blocker_count == 1
    assert decision.advisory_count == 5
    assert "fail-closed" in decision.justification


@pytest.mark.parametrize("policy", _POLICIES)
def test_findings_alone_have_the_empty_vote_and_never_approve(policy):
    empty_vote = _evaluate([], policy)

    decision = _evaluate(_findings(), policy)

    assert decision.action == empty_vote.action
    assert not decision.consensus_achieved
    assert decision.action not in (PolicyAction.PROCEED, PolicyAction.PROCEED_WITH_LOG)
    assert (
        decision.pass_count,
        decision.warn_count,
        decision.blocker_count,
        decision.total_count,
        decision.advisory_count,
    ) == (0, 0, 0, 0, 5)


def _protocol(policy=DisagreementPolicy.MAJORITY) -> Protocol:
    return Protocol(
        protocol_id="coverage-advice-test",
        name="Coverage advice test",
        version="1.0.0",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit"],
                validators=["quality", "acceptance"],
            )
        ],
        validators=[
            Validator(
                validator_id="quality",
                validator_type="quality",
                evaluation_phase="post_execute",
                criteria=["check the work"],
            ),
            Validator(
                validator_id="acceptance",
                validator_type="acceptance",
                evaluation_phase="post_execute",
                criteria=["meet the request"],
            ),
        ],
        disagreement_policy=policy,
        initial_mode="producer",
    )


def _state():
    return {
        "task": {"id": "coverage-task", "spec": "test spec"},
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
        "halt_type": None,
        "pending_disagreement": None,
        "metadata": {},
        "messages": [],
        "summary": "",
        "spawned_subtasks": [],
        "needs_recovery": False,
    }


def _validator_fn(results):
    def run(task, validators, shell_mcp, **kwargs):
        return list(results)

    return run


def test_run_with_five_findings_ends_without_a_second_round():
    results = [
        _result("quality", "pass"),
        _result("acceptance", "pass"),
        *_findings(),
    ]
    audit = MagicMock()
    with GraphBuilder(
        _protocol(), validator_fn=_validator_fn(results), audit_log=audit
    ) as builder:
        state = builder._post_validate_node(_state())

    assert state["is_blocked"] is False
    assert state["needs_recovery"] is False
    assert state["spawned_subtasks"] == []
    assert state["metadata"]["post_validation"]["outcome"] == "passed"
    assert state["policy_decision"]["action"] == PolicyAction.PROCEED_WITH_LOG
    assert state["policy_decision"]["pass_count"] == 2
    assert state["policy_decision"]["warn_count"] == 0
    assert state["policy_decision"]["total_count"] == 2
    assert state["policy_decision"]["advisory_count"] == 5
    assert len(state["validation_results"]) == 7
    assert sum(
        result["validator_id"] == "coverage_accountability"
        for result in state["validation_results"]
    ) == 5

    validate_events = [
        call.args[1]
        for call in audit.append_event.call_args_list
        if call.args and call.args[0] == "validate"
    ]
    assert validate_events[-1]["policy_decision"] == "log"
    assert sum(
        result["validator_id"] == "coverage_accountability"
        for result in validate_events[-1]["results"]
    ) == 5


def test_another_checks_recovery_carries_findings_as_information():
    results = [
        _result("quality", "pass"),
        _result("acceptance", "warn"),
        *_findings(),
    ]
    with GraphBuilder(
        _protocol(DisagreementPolicy.UNANIMOUS),
        validator_fn=_validator_fn(results),
    ) as builder:
        state = builder._post_validate_node(_state())

    assert state["needs_recovery"] is True
    assert len(state["spawned_subtasks"]) == 1
    failures = state["spawned_subtasks"][0]["prior_failures"]
    assert any(failure["validator_id"] == "acceptance" for failure in failures)
    assert sum(
        failure["validator_id"] == "coverage_accountability"
        for failure in failures
    ) == 5
