"""Tests for disagreement policy evaluator.

FILE: tests/engine/test_policy.py

Matrix tests covering all validator combinations × all policies.
Ensures 100% coverage of policy logic.
"""

import pytest
from unittest.mock import MagicMock
from snodo.compiler.models import DisagreementPolicy
from snodo.core.interfaces import ValidatorResult
from snodo.engine.policy import PolicyAction, PolicyEvaluator, evaluate_policy

# ========== HELPER FUNCTIONS ==========

def make_result(validator_id: str, severity: str) -> ValidatorResult:
    """Create a ValidatorResult for testing."""
    return ValidatorResult(
        validator_id=validator_id,
        severity=severity,
        justification=f"{severity} justification"
    )


# ========== INITIALIZATION TESTS ==========

def test_evaluator_init_defaults():
    """Test PolicyEvaluator initialization with defaults."""
    evaluator = PolicyEvaluator()
    assert evaluator.quorum_threshold == 0.67


def test_evaluator_init_custom_threshold():
    """Test PolicyEvaluator with custom threshold."""
    evaluator = PolicyEvaluator(quorum_threshold=0.75)
    assert evaluator.quorum_threshold == 0.75


def test_policy_action_msgpack_registered(recwarn):
    """PolicyAction deserializes from langgraph JsonPlusSerializer without warnings (Fixes #43)."""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    serde = JsonPlusSerializer()
    _, data = serde.dumps_typed(PolicyAction.PROCEED)
    loaded = serde.loads_typed(("msgpack", data))
    assert loaded == PolicyAction.PROCEED

    for w in recwarn.list:
        assert "PolicyAction" not in str(w.message)


def test_evaluator_init_invalid_threshold_low():
    """Test PolicyEvaluator rejects threshold < 0."""
    with pytest.raises(ValueError, match="must be between 0.0 and 1.0"):
        PolicyEvaluator(quorum_threshold=-0.1)


def test_evaluator_init_invalid_threshold_high():
    """Test PolicyEvaluator rejects threshold > 1."""
    with pytest.raises(ValueError, match="must be between 0.0 and 1.0"):
        PolicyEvaluator(quorum_threshold=1.1)


# ========== EMPTY RESULTS TESTS ==========

def test_empty_results_halts():
    """Test that empty results list halts."""
    evaluator = PolicyEvaluator()

    decision = evaluator.evaluate([], DisagreementPolicy.UNANIMOUS, phase="post_execute")

    assert decision.action == PolicyAction.HALT
    assert not decision.consensus_achieved
    assert decision.total_count == 0
    assert "No validator results" in decision.justification


# ========== BLOCKER TESTS (Always HALT) ==========

def test_single_blocker_halts_unanimous():
    """Test single blocker halts with UNANIMOUS policy."""
    evaluator = PolicyEvaluator()
    results = [make_result("v1", "blocker")]

    decision = evaluator.evaluate(results, DisagreementPolicy.UNANIMOUS, phase="post_execute")

    assert decision.action == PolicyAction.HALT
    assert not decision.consensus_achieved
    assert decision.blocker_count == 1
    assert "blocker" in decision.justification.lower()


def test_blocker_with_passes_halts():
    """Test blocker halts even if other validators pass."""
    evaluator = PolicyEvaluator()
    results = [
        make_result("v1", "pass"),
        make_result("v2", "pass"),
        make_result("v3", "blocker")
    ]

    decision = evaluator.evaluate(results, DisagreementPolicy.ANY, phase="post_execute")

    assert decision.action == PolicyAction.HALT
    assert decision.blocker_count == 1


# ========== UNANIMOUS POLICY TESTS ==========

def test_unanimous_all_pass():
    """Test unanimous with all pass."""
    evaluator = PolicyEvaluator()
    results = [
        make_result("v1", "pass"),
        make_result("v2", "pass"),
        make_result("v3", "pass")
    ]

    decision = evaluator.evaluate(results, DisagreementPolicy.UNANIMOUS, phase="post_execute")

    assert decision.action == PolicyAction.PROCEED
    assert decision.consensus_achieved
    assert decision.pass_count == 3
    assert decision.warn_count == 0
    assert "Unanimous pass" in decision.justification


def test_unanimous_all_pass_with_warnings():
    """Unanimous: 2 pass + 1 warn → ESCALATE (warn withholds approval)."""
    evaluator = PolicyEvaluator()
    results = [
        make_result("v1", "pass"),
        make_result("v2", "warn"),
        make_result("v3", "pass")
    ]

    decision = evaluator.evaluate(results, DisagreementPolicy.UNANIMOUS, phase="post_execute")

    # warn does NOT count as pass → 2/3 pass < 3 total → ESCALATE
    assert decision.action == PolicyAction.ESCALATE
    assert not decision.consensus_achieved
    assert decision.pass_count == 2
    assert decision.warn_count == 1
    assert "unanimous" in decision.justification.lower() or "all validators" in decision.justification.lower()


def capped_blocker(validator_id="capped"):
    return ValidatorResult(validator_id=validator_id, severity="warn",
                           severity_original="blocker", justification="capped")


def test_unanimous_capped_blockers_are_advisory():
    results = [make_result("pass", "pass"), capped_blocker("first"), capped_blocker("second")]
    decision = PolicyEvaluator().evaluate(results, DisagreementPolicy.UNANIMOUS, phase="post_execute")
    assert decision.action == PolicyAction.PROCEED_WITH_LOG
    assert decision.consensus_achieved
    assert (decision.pass_count, decision.warn_count, decision.blocker_count, decision.total_count) == (1, 2, 0, 3)
    assert "first" in decision.justification and "second" in decision.justification


def test_unanimous_capped_and_genuine_warning_escalates():
    results = [make_result("pass", "pass"), capped_blocker(), make_result("genuine", "warn")]
    decision = PolicyEvaluator().evaluate(results, DisagreementPolicy.UNANIMOUS, phase="post_execute")
    assert decision.action == PolicyAction.ESCALATE
    assert not decision.consensus_achieved
    assert (decision.pass_count, decision.warn_count, decision.blocker_count) == (1, 2, 0)


@pytest.mark.parametrize("result", [
    make_result("blocker", "blocker"),
    ValidatorResult(validator_id="error", severity="warn", severity_original="blocker",
                    justification="failed", error=True),
])
def test_unanimous_capped_warning_cannot_override_halt(result):
    decision = PolicyEvaluator().evaluate([capped_blocker(), result], DisagreementPolicy.UNANIMOUS,
                                          phase="post_execute")
    assert decision.action == PolicyAction.HALT
    assert not decision.consensus_achieved


@pytest.mark.parametrize("passes, expected", [(0, PolicyAction.ESCALATE),
                                               (1, PolicyAction.ESCALATE),
                                               (2, PolicyAction.PROCEED_WITH_LOG)])
def test_majority_capped_warning_still_requires_majority_passes(passes, expected):
    results = [make_result(str(i), "pass") for i in range(passes)] + [capped_blocker()]
    if passes == 1:
        results.append(make_result("genuine", "warn"))
    decision = PolicyEvaluator().evaluate(results, DisagreementPolicy.MAJORITY, phase="post_execute")
    assert decision.action == expected
    assert decision.pass_count == passes


# ========== MAJORITY POLICY TESTS ==========

def test_majority_all_pass():
    """Test majority with all pass."""
    evaluator = PolicyEvaluator()
    results = [
        make_result("v1", "pass"),
        make_result("v2", "pass"),
        make_result("v3", "pass")
    ]

    decision = evaluator.evaluate(results, DisagreementPolicy.MAJORITY, phase="post_execute")

    assert decision.action == PolicyAction.PROCEED
    assert decision.consensus_achieved
    assert "Majority pass" in decision.justification


def test_majority_simple_majority():
    """Test majority with simple majority (2/3)."""
    evaluator = PolicyEvaluator()
    results = [
        make_result("v1", "pass"),
        make_result("v2", "pass"),
        make_result("v3", "warn")
    ]

    decision = evaluator.evaluate(results, DisagreementPolicy.MAJORITY, phase="post_execute")

    assert decision.action == PolicyAction.PROCEED_WITH_LOG
    assert decision.consensus_achieved
    assert decision.pass_count == 2


# ========== QUORUM POLICY TESTS ==========

def test_quorum_meets_threshold():
    """Quorum: 3 pass → meets threshold (3 >= 2.01)."""
    evaluator = PolicyEvaluator(quorum_threshold=0.67)
    results = [
        make_result("v1", "pass"),
        make_result("v2", "pass"),
        make_result("v3", "pass")
    ]

    decision = evaluator.evaluate(results, DisagreementPolicy.QUORUM, phase="post_execute")

    assert decision.action == PolicyAction.PROCEED
    assert decision.consensus_achieved
    assert "Quorum pass" in decision.justification


# ========== ANY POLICY TESTS ==========

def test_any_single_pass():
    """Test ANY with single pass."""
    evaluator = PolicyEvaluator()
    results = [make_result("v1", "pass")]

    decision = evaluator.evaluate(results, DisagreementPolicy.ANY, phase="post_execute")

    assert decision.action == PolicyAction.PROCEED
    assert decision.consensus_achieved
    assert "At least one pass" in decision.justification


# ========== CONVENIENCE FUNCTION TESTS ==========

def test_convenience_function():
    """Test evaluate_policy convenience function."""
    results = [
        make_result("v1", "pass"),
        make_result("v2", "pass")
    ]

    decision = evaluate_policy(results, DisagreementPolicy.UNANIMOUS)

    assert decision.action == PolicyAction.PROCEED
    assert decision.consensus_achieved


# ========== RECOVERY PRE-EXECUTE TESTS ==========

def test_pre_execute_recovery_tree_state_finding_does_not_block():
    """In recovery (is_recovery=True), pre-execute warnings/blockers pass forward as evidence without blocking."""
    evaluator = PolicyEvaluator()
    results = [
        make_result("v1", "warn"),
        make_result("v2", "blocker"),
    ]

    decision = evaluator.evaluate(
        results, DisagreementPolicy.UNANIMOUS, is_recovery=True, phase="pre_execute"
    )

    assert decision.action == PolicyAction.PROCEED_WITH_LOG
    assert decision.consensus_achieved
    assert "Pre-execute recovery finding(s)" in decision.justification


def test_pre_execute_recovery_operational_error_still_halts():
    """Operational errors (error=True) during pre-execute recovery still halt fail-closed."""
    evaluator = PolicyEvaluator()
    err_result = ValidatorResult(
        validator_id="v1",
        severity="blocker",
        justification="Internal error",
        error=True,
    )

    decision = evaluator.evaluate(
        [err_result], DisagreementPolicy.UNANIMOUS, is_recovery=True, phase="pre_execute"
    )

    assert decision.action == PolicyAction.HALT
    assert not decision.consensus_achieved
    assert "fail-closed" in decision.justification


def test_post_execute_recovery_finding_blocks_normally():
    """Post-execute findings in recovery evaluate normally and block under UNANIMOUS policy."""
    evaluator = PolicyEvaluator()
    results = [make_result("v1", "blocker")]

    decision = evaluator.evaluate(
        results, DisagreementPolicy.UNANIMOUS, is_recovery=True, phase="post_execute"
    )

    assert decision.action == PolicyAction.HALT
    assert not decision.consensus_achieved
    assert "1 blocker(s) present" in decision.justification


def test_run_validators_pre_execute_recovery_caps_severity():
    """run_validators caps pre-execute recovery findings to pass while preserving original severity."""
    from snodo.compiler.models import Mode, Protocol, Validator
    from snodo.core.interfaces import Task
    from snodo.validators.runner import run_validators

    v = Validator(validator_id="arch", validator_type="quality", evaluation_phase="pre_execute")
    mode = Mode(mode_id="test", name="test", tools=[], validators=["arch"])
    protocol = Protocol(protocol_id="test", name="test", initial_mode="test", modes=[mode], validators=[v])
    task = Task(id="t1", spec="test task", depth=1)

    def mock_dispatch(val, ctx, reg):
        return ValidatorResult(validator_id="arch", severity="warn", justification="stale CSS rule")

    results, cap_originals = run_validators(
        protocol=protocol,
        validators=[v],
        task=task,
        phase="pre_execute",
        dispatch_fn=mock_dispatch,
    )

    assert len(results) == 1
    assert results[0].severity == "pass"
    assert "Pre-execute recovery finding (warn)" in results[0].justification
    assert cap_originals["arch"] == "warn"


def test_run_validators_tool_access_refusal_is_uncapped_blocker():
    """An opted-in validator refuses missing verification capability."""
    from snodo.compiler.models import Mode, Protocol, Validator
    from snodo.core.interfaces import Task
    from snodo.validators.runner import run_validators

    validator = Validator(
        validator_id="acceptance",
        validator_type="acceptance",
        check_tool_access=True,
        tools=[],
        severity_cap="warn",
    )
    protocol = Protocol(
        protocol_id="test", name="test",
        modes=[Mode(mode_id="test", name="test", tools=[], validators=["acceptance"])],
        validators=[validator],
        initial_mode="test",
    )

    def dispatch(val, ctx, reg):
        return ValidatorResult(
            validator_id=val.validator_id,
            severity="pass",
            justification="criterion requires a runtime check",
            tool_access_missing={
                "criterion": "confirm the migration ran",
                "capability": "database runtime inspection",
            },
        )

    results, cap_originals = run_validators(
        protocol=protocol,
        validators=[validator],
        task=Task(id="t1", spec="Migrate the database", depth=1),
        validator_config=MagicMock(max_tokens=100, max_tool_turns=1),
        dispatch_fn=dispatch,
    )

    assert results[0].severity == "blocker"
    assert "confirm the migration ran" in results[0].justification
    assert "database runtime inspection" in results[0].justification
    assert "recon" in results[0].justification
    assert cap_originals == {}


def test_run_validators_tool_access_signal_is_ignored_when_opted_out():
    """Validators retain their existing behavior until they opt in."""
    from snodo.compiler.models import Mode, Protocol, Validator
    from snodo.core.interfaces import Task
    from snodo.validators.runner import run_validators

    validator = Validator(
        validator_id="acceptance", validator_type="acceptance", tools=[], severity_cap="warn"
    )
    protocol = Protocol(
        protocol_id="test", name="test",
        modes=[Mode(mode_id="test", name="test", tools=[], validators=["acceptance"])],
        validators=[validator],
        initial_mode="test",
    )

    results, _ = run_validators(
        protocol=protocol,
        validators=[validator],
        task=Task(id="t1", spec="Migrate the database"),
        validator_config=MagicMock(max_tokens=100, max_tool_turns=1),
        dispatch_fn=lambda val, ctx, reg: ValidatorResult(
            validator_id=val.validator_id,
            severity="pass",
            justification="uncheckable",
            tool_access_missing={"criterion": "migration", "capability": "runtime"},
        ),
    )

    assert results[0].severity == "pass"


# ========== A NON-VERDICT IS AN ERROR (Fixes #278) ==========
#
# A validator always carries a verdict. A judge that could not reach one is an
# operational error (error=True) and halts fail-closed; it is never excluded
# from the counts or converted into a pass.

_POLICIES = [
    DisagreementPolicy.UNANIMOUS,
    DisagreementPolicy.MAJORITY,
    DisagreementPolicy.QUORUM,
    DisagreementPolicy.ANY,
]


@pytest.mark.parametrize("policy", _POLICIES)
def test_no_verdict_error_halts_every_policy(policy):
    """A judge that produced no verdict is an error; no policy can escape it."""
    evaluator = PolicyEvaluator()
    results = [
        make_result("v1", "pass"),
        make_result("v2", "pass"),
        ValidatorResult(
            validator_id="v3",
            severity="blocker",
            justification="Validator did not return a verdict. Fail-closed.",
            error=True,
        ),
    ]

    decision = evaluator.evaluate(results, policy, phase="post_execute")

    assert decision.action == PolicyAction.HALT
    assert not decision.consensus_achieved
    assert "fail-closed" in decision.justification


def test_error_is_never_counted_as_a_pass():
    """An operational error moves no pass count — it is never a pass vote."""
    evaluator = PolicyEvaluator()
    err = ValidatorResult(validator_id="v1", severity="blocker",
                          justification="no verdict", error=True)
    results = [make_result("v2", "pass"), err]

    decision = evaluator.evaluate(results, DisagreementPolicy.UNANIMOUS,
                                  phase="post_execute")

    assert decision.pass_count == 1
    assert decision.action == PolicyAction.HALT
    assert "fail-closed" in decision.justification
