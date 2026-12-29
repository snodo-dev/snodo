"""Comprehensive tests for protocol verifier.

Tests cover:
- Each WF rule individually
- Valid protocols that pass all checks
- Invalid protocols that fail with specific exceptions
- 100% code coverage
"""

import pytest
from snodo.compiler.models import (
    Constraint,
    DisagreementPolicy,
    Mode,
    Module,
    Protocol,
    Plan,
    Role,
    Validator,
)
from snodo.compiler.verifier import (
    ProtocolVerifier,
    ProtocolWellFormednessError,
    VerificationResult,
    WellFormednessViolation,
    WF1Violation,
    WF2Violation,
    WF3Violation,
    WF4Violation,
    WF5Violation,
    MalformedModuleDeclarationError,
    verify_protocol,
    verify_plan,
)
from snodo.core.interfaces import Task

# ========== HELPER FUNCTIONS ==========

def create_minimal_valid_protocol() -> Protocol:
    """Create a minimal valid protocol for testing."""
    return Protocol(
        protocol_id="test_proto",
        name="Test Protocol",
        modes=[Mode(mode_id="start", name="Start Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="start"
    )


# ========== VALID PROTOCOL TESTS ==========

def test_minimal_valid_protocol_passes():
    """Test that a minimal valid protocol passes all checks."""
    protocol = create_minimal_valid_protocol()
    result = verify_protocol(protocol)

    assert result.passed
    assert len(result.errors) == 0
    assert bool(result) is True  # Test __bool__ method


def test_full_valid_protocol_passes():
    """Test that a complete valid protocol passes all checks."""
    protocol = Protocol(
        protocol_id="full_proto",
        name="Full Protocol",
        modes=[
            Mode(
                mode_id="plan",
                name="Planning",
                tools=["tool1", "tool2"],
                validators=["v1"],
                constraints=[Constraint(
                    constraint_id="c1",
                    description="Plan constraint",
                    expression="has_plan()"
                )]
            ),
            Mode(
                mode_id="impl",
                name="Implementation",
                tools=["tool3", "tool4"],
                validators=["v1", "v2"]
            )
        ],
        roles=[
            Role(role_id="r1", name="Role 1"),
            Role(role_id="r2", name="Role 2")
        ],
        validators=[
            Validator(validator_id="v1", validator_type="security"),
            Validator(
                validator_id="v2",
                validator_type="architecture",
                constraints=[Constraint(
                    constraint_id="c2",
                    description="Arch constraint",
                    expression="is_modular()"
                )]
            )
        ],
        initial_mode="plan",
        disagreement_policy=DisagreementPolicy.MAJORITY,
        global_constraints=[Constraint(
            constraint_id="gc1",
            description="Global constraint",
            expression="valid()"
        )]
    )

    result = verify_protocol(protocol)
    assert result.passed
    assert len(result.errors) == 0


def test_verifier_class_interface():
    """Test ProtocolVerifier class can be used directly."""
    protocol = create_minimal_valid_protocol()
    verifier = ProtocolVerifier(protocol)
    result = verifier.verify()

    assert result.passed
    assert isinstance(result, VerificationResult)


# ========== WF1: MODE SEPARATION TESTS ==========

def test_wf1_non_exclusive_tools_may_be_shared():
    """Two modes sharing a non-exclusive tool (edit) pass WF1."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=["edit", "dispatch"]),
            Mode(mode_id="m2", name="Mode 2", tools=["edit", "review"]),
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf1()  # Should not raise


def test_wf1_disjoint_exclusive_tools_pass():
    """Modes with distinct exclusive tools pass WF1."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=["a", "b", "approve"]),
            Mode(mode_id="m2", name="Mode 2", tools=["c", "d", "merge"]),
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf1()  # Should not raise


def test_wf1_shared_exclusive_tool_fails():
    """Two modes holding the same exclusive tool fail WF1, naming both modes."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=["edit", "approve"]),
            Mode(mode_id="m2", name="Mode 2", tools=["approve", "merge"]),
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF1Violation, match="approve"):
        verifier.check_wf1()


def test_wf1_shared_exclusive_tool_names_both_modes():
    """The WF1 error names the exclusive tool and both holding modes."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="alpha", name="Alpha", tools=["merge"]),
            Mode(mode_id="beta", name="Beta", tools=["merge"]),
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="alpha"
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF1Violation) as exc:
        verifier.check_wf1()
    msg = str(exc.value)
    assert "merge" in msg
    assert "alpha" in msg
    assert "beta" in msg


def test_wf1_exclusive_tools_cannot_be_shrunk():
    """A protocol cannot shrink the exclusive set: approve/merge stay exclusive."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=["approve"]),
            Mode(mode_id="m2", name="Mode 2", tools=["approve"]),
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1",
        exclusive_tools={"merge"},  # attempts to drop 'approve' from the set
    )

    # 'approve' is still exclusive via the enforced default.
    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF1Violation, match="approve"):
        verifier.check_wf1()


def test_wf1_exclusive_tools_can_be_extended():
    """A protocol may extend the exclusive set; shared extra tool fails WF1."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=["deploy"]),
            Mode(mode_id="m2", name="Mode 2", tools=["deploy"]),
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1",
        exclusive_tools={"approve", "merge", "deploy"},
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF1Violation, match="deploy"):
        verifier.check_wf1()


def test_wf1_empty_tool_sets_pass():
    """Test that modes with empty tool sets pass WF1."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=[]),
            Mode(mode_id="m2", name="Mode 2", tools=[])
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf1()  # Should not raise


# ========== WF2: ROLE UNIQUENESS TESTS ==========

def test_wf2_unique_roles_pass():
    """Test that unique role IDs pass WF2."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        roles=[
            Role(role_id="r1", name="Role 1"),
            Role(role_id="r2", name="Role 2"),
            Role(role_id="r3", name="Role 3")
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf2()  # Should not raise


def test_wf2_duplicate_roles_fail():
    """Test that duplicate role IDs fail WF2."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        roles=[
            Role(role_id="r1", name="Role 1"),
            Role(role_id="r1", name="Role 1 Duplicate"),  # Duplicate
            Role(role_id="r2", name="Role 2")
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF2Violation, match="Duplicate role IDs"):
        verifier.check_wf2()


def test_wf2_no_roles_pass():
    """Test that protocols with no roles pass WF2."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        roles=[],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf2()  # Should not raise


# ========== WF3: VALIDATOR COVERAGE TESTS ==========

def test_wf3_all_validators_defined_pass():
    """Test that all referenced validators exist passes WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", validators=["v1", "v2"]),
            Mode(mode_id="m2", name="Mode 2", validators=["v1"])
        ],
        validators=[
            Validator(validator_id="v1", validator_type="security"),
            Validator(validator_id="v2", validator_type="architecture")
        ],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf3()  # Should not raise


def test_wf3_undefined_validator_fails():
    """Test that undefined validator reference fails WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode", validators=["v1", "v_undefined"])
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF3Violation, match="undefined validator"):
        verifier.check_wf3()


def test_wf3_invalid_initial_mode_fails():
    """Test that invalid initial mode fails WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="nonexistent"
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF3Violation, match="Initial mode.*not defined"):
        verifier.check_wf3()


@pytest.mark.parametrize("policy", [DisagreementPolicy.UNANIMOUS, DisagreementPolicy.MAJORITY, DisagreementPolicy.QUORUM])
@pytest.mark.parametrize("cap", ["warn", "pass"])
def test_wf4_degenerate_single_capped_quality_validator_warns(policy, cap):
    """A sole capped quality validator warns under every disagreement policy."""
    from snodo.compiler.models import Severity

    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode", tools=[], validators=["quality", "v2"])],
        validators=[
            Validator(
                validator_id="quality",
                validator_type="quality",
                evaluation_phase="post_execute",
                severity_cap=Severity(cap),
            ),
            Validator(
                validator_id="v2",
                validator_type="architecture",
                evaluation_phase="pre_execute",
            ),
        ],
        initial_mode="m1",
        disagreement_policy=policy,
    )

    result = verify_protocol(protocol)
    assert result.passed is True
    warning = next(w for w in result.warnings if "Exactly one quality validator" in w)
    assert f"capped at '{cap}'" in warning
    assert "cap-lowered verdict cannot block" in warning
    assert "under any disagreement policy" in warning


@pytest.mark.parametrize("caps", [[None], ["blocker"], ["warn", None], []])
def test_wf4_no_degenerate_warning_for_other_quality_shapes(caps):
    from snodo.compiler.models import Severity

    validators = [
        Validator(validator_id=f"q{i}", validator_type="quality",
                  severity_cap=Severity(cap) if cap else None)
        for i, cap in enumerate(caps)
    ]
    validators.append(Validator(validator_id="security", validator_type="security"))
    protocol = Protocol(
        protocol_id="test", name="Test", modes=[Mode(mode_id="m1", name="Mode")],
        validators=validators, initial_mode="m1", disagreement_policy=DisagreementPolicy.UNANIMOUS,
    )
    verifier = ProtocolVerifier(protocol)
    verifier.check_wf4()
    assert not any("Exactly one quality validator" in w for w in verifier.warnings)


# ========== WF4: POLICY COMPLETENESS TESTS ==========

def test_wf4_unanimous_with_one_validator_passes():
    """Test UNANIMOUS policy with 1+ validators passes WF4."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1",
        disagreement_policy=DisagreementPolicy.UNANIMOUS
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf4()  # Should not raise


def test_wf4_majority_with_two_validators_passes():
    """Test MAJORITY policy with 2+ validators passes WF4."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[
            Validator(validator_id="v1", validator_type="security"),
            Validator(validator_id="v2", validator_type="architecture")
        ],
        initial_mode="m1",
        disagreement_policy=DisagreementPolicy.MAJORITY
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf4()  # Should not raise


def test_wf4_majority_with_one_validator_fails():
    """Test MAJORITY policy with <2 validators fails WF4."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1",
        disagreement_policy=DisagreementPolicy.MAJORITY
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF4Violation, match="MAJORITY policy requires at least 2"):
        verifier.check_wf4()


def test_wf4_quorum_with_few_validators_warns():
    """Test QUORUM policy with <3 validators generates warning."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[
            Validator(validator_id="v1", validator_type="security"),
            Validator(validator_id="v2", validator_type="architecture")
        ],
        initial_mode="m1",
        disagreement_policy=DisagreementPolicy.QUORUM
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf4()
    assert len(verifier.warnings) > 0
    assert "QUORUM" in verifier.warnings[0]


def test_wf4_unanimous_single_post_execute_warns():
    """UNANIMOUS with exactly one post_execute validator warns about the veto.

    A single post-execute validator is the only judge of completed work under
    unanimous (total_count == 1), so its warn/blocker — including operational
    noise — is an unopposed veto (Fixes #41).
    """
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[
            Validator(validator_id="pre", validator_type="security",
                      evaluation_phase="pre_execute"),
            Validator(validator_id="post", validator_type="quality",
                      evaluation_phase="post_execute"),
        ],
        initial_mode="m1",
        disagreement_policy=DisagreementPolicy.UNANIMOUS
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf4()
    assert any("UNANIMOUS" in w and "POST_EXECUTE" in w for w in verifier.warnings)


def test_wf4_unanimous_no_veto_with_two_post_execute():
    """Two post_execute validators under UNANIMOUS do not warn — no unopposed veto."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[
            Validator(validator_id="q", validator_type="quality",
                      evaluation_phase="post_execute"),
            Validator(validator_id="a", validator_type="acceptance",
                      evaluation_phase="post_execute"),
        ],
        initial_mode="m1",
        disagreement_policy=DisagreementPolicy.UNANIMOUS
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf4()
    assert not any("POST_EXECUTE" in w for w in verifier.warnings)


# ========== WF5: CONSTRAINT CONSISTENCY TESTS ==========

def test_wf5_unique_constraints_pass():
    """Test that unique constraint IDs pass WF5."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="m1",
                name="Mode",
                constraints=[Constraint(
                    constraint_id="c1",
                    description="Test",
                    expression="valid()"
                )]
            )
        ],
        validators=[Validator(
            validator_id="v1",
            validator_type="security",
            constraints=[Constraint(
                constraint_id="c2",
                description="Test",
                expression="secure()"
            )]
        )],
        initial_mode="m1",
        global_constraints=[Constraint(
            constraint_id="c3",
            description="Test",
            expression="global()"
        )]
    )

    verifier = ProtocolVerifier(protocol)
    verifier.check_wf5()  # Should not raise


def test_wf5_duplicate_constraint_ids_fail():
    """Test that duplicate constraint IDs fail WF5."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="m1",
                name="Mode",
                constraints=[Constraint(
                    constraint_id="c1",
                    description="Test",
                    expression="valid()"
                )]
            )
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1",
        global_constraints=[Constraint(
            constraint_id="c1",  # Duplicate
            description="Test",
            expression="global()"
        )]
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF5Violation, match="Duplicate constraint IDs"):
        verifier.check_wf5()


def test_wf5_empty_expression_fails():
    """Test that empty constraint expression fails WF5."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1",
        global_constraints=[Constraint(
            constraint_id="c1",
            description="Test",
            expression=""  # Empty expression
        )]
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF5Violation, match="empty expression"):
        verifier.check_wf5()


def test_wf5_whitespace_expression_fails():
    """Test that whitespace-only expression fails WF5."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1",
        global_constraints=[Constraint(
            constraint_id="c1",
            description="Test",
            expression="   "  # Whitespace only
        )]
    )

    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF5Violation, match="empty expression"):
        verifier.check_wf5()


# ========== INTEGRATION TESTS ==========

def test_verify_catches_multiple_violations():
    """Test that verify() catches all violations in sequence."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=["approve"]),
            Mode(mode_id="m2", name="Mode 2", tools=["approve"])  # WF1 violation
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )

    result = verify_protocol(protocol)
    assert not result.passed
    assert len(result.errors) > 0
    assert "WF1" in result.errors[0]


def test_verification_result_bool_conversion():
    """Test VerificationResult __bool__ method."""
    # Passing result
    result = VerificationResult(passed=True, errors=[], warnings=[])
    assert bool(result) is True

    # Failing result
    result = VerificationResult(passed=False, errors=["error"], warnings=[])
    assert bool(result) is False


def test_verify_stops_on_first_error():
    """Test that verify() stops on first violation."""
    # Create protocol with multiple violations
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1", tools=["a"]),
            Mode(mode_id="m2", name="Mode 2", tools=["a"])  # WF1
        ],
        roles=[
            Role(role_id="r1", name="Role"),
            Role(role_id="r1", name="Role")  # WF2
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="nonexistent"  # WF3
    )

    result = verify_protocol(protocol)
    assert not result.passed
    # Should catch first violation and stop
    assert len(result.errors) >= 1


def test_all_wf_violation_exceptions_exist():
    """Test that all WF violation exception classes exist."""
    assert issubclass(WF1Violation, WellFormednessViolation)
    assert issubclass(WF2Violation, WellFormednessViolation)
    assert issubclass(WF3Violation, WellFormednessViolation)
    assert issubclass(WF4Violation, WellFormednessViolation)
    assert issubclass(WF5Violation, WellFormednessViolation)


# ========== PROTOCOL WELL-FORMEDNESS ERROR ==========

def test_protocol_wellformedness_error():
    """Test ProtocolWellFormednessError formatting."""
    err = ProtocolWellFormednessError(["WF1: overlap", "WF3: missing coverage"])
    assert err.violations == ["WF1: overlap", "WF3: missing coverage"]
    assert "WF1: overlap" in str(err)
    assert "WF3: missing coverage" in str(err)


def test_protocol_wellformedness_error_single():
    """Test ProtocolWellFormednessError with a single violation."""
    err = ProtocolWellFormednessError(["WF3 Violation: bad"])
    assert len(err.violations) == 1
    assert "well-formedness" in str(err).lower()


# ========== WF3: PHASE COVERAGE TESTS (DISPATCH) ==========

def test_wf3_dispatch_mode_with_pre_execute_passes():
    """Dispatching mode with pre_execute validator passes WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit", "dispatch"],
                validators=["v1"],
            )
        ],
        validators=[
            Validator(
                validator_id="v1",
                validator_type="security",
                evaluation_phase="pre_execute",
            )
        ],
        initial_mode="producer",
    )
    verifier = ProtocolVerifier(protocol)
    verifier.check_wf3()  # Should not raise


def test_wf3_dispatch_mode_with_only_post_execute_fails():
    """Dispatching mode with only post_execute validator fails WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit", "dispatch"],
                validators=["v1"],
            )
        ],
        validators=[
            Validator(
                validator_id="v1",
                validator_type="quality",
                evaluation_phase="post_execute",
            )
        ],
        initial_mode="producer",
    )
    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF3Violation, match="no pre_execute validators"):
        verifier.check_wf3()


def test_wf3_dispatch_mode_with_empty_validators_fails():
    """Dispatching mode with no validators at all fails WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit", "dispatch"],
                validators=[],
            )
        ],
        validators=[
            Validator(validator_id="v1", validator_type="security")
        ],
        initial_mode="producer",
    )
    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF3Violation, match="no pre_execute validators"):
        verifier.check_wf3()


def test_wf3_non_dispatch_mode_without_validators_passes():
    """Non-dispatching mode without validators passes WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="reviewer",
                name="Reviewer",
                tools=["review", "approve"],
                validators=[],
            )
        ],
        validators=[
            Validator(validator_id="v1", validator_type="security")
        ],
        initial_mode="reviewer",
    )
    verifier = ProtocolVerifier(protocol)
    verifier.check_wf3()  # Should not raise


def test_wf3_dispatch_with_both_phases_passes():
    """Dispatching mode with both pre and post validators passes WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit", "dispatch"],
                validators=["v1", "v2"],
            )
        ],
        validators=[
            Validator(
                validator_id="v1",
                validator_type="security",
                evaluation_phase="pre_execute",
            ),
            Validator(
                validator_id="v2",
                validator_type="quality",
                evaluation_phase="post_execute",
            ),
        ],
        initial_mode="producer",
    )
    verifier = ProtocolVerifier(protocol)
    verifier.check_wf3()  # Should not raise


def test_wf3_multiple_dispatch_modes_one_uncovered():
    """Two dispatch modes, one uncovered — fails WF3."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="m1",
                name="Mode 1",
                tools=["dispatch"],
                validators=["v1"],
            ),
            Mode(
                mode_id="m2",
                name="Mode 2",
                tools=["dispatch", "other"],
                validators=["v2"],
            ),
        ],
        validators=[
            Validator(
                validator_id="v1",
                validator_type="security",
                evaluation_phase="pre_execute",
            ),
            Validator(
                validator_id="v2",
                validator_type="quality",
                evaluation_phase="post_execute",
            ),
        ],
        initial_mode="m1",
    )
    verifier = ProtocolVerifier(protocol)
    with pytest.raises(WF3Violation, match="m2"):
        verifier.check_wf3()


def test_wf3_via_verify_protocol_integration():
    """verify_protocol catches WF3 phase coverage failure."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit", "dispatch"],
                validators=["v1"],
            )
        ],
        validators=[
            Validator(
                validator_id="v1",
                validator_type="quality",
                evaluation_phase="post_execute",
            )
        ],
        initial_mode="producer",
    )
    result = verify_protocol(protocol)
    assert not result.passed
    assert any("no pre_execute" in e for e in result.errors)


# ========== MODULE DECLARATION VALIDATION TESTS (ADR 041) ==========

def _base_protocol(**kwargs) -> Protocol:
    """Minimal valid protocol as a base for module declaration tests."""
    defaults = dict(
        protocol_id="module_test",
        name="Module Test Protocol",
        modes=[Mode(mode_id="start", name="Start")],
        validators=[
            Validator(validator_id="v1", validator_type="quality"),
            Validator(validator_id="v2", validator_type="security"),
        ],
        initial_mode="start",
    )
    defaults.update(kwargs)
    return Protocol(**defaults)


def test_modules_no_modules_passes():
    """A protocol with no modules field passes validation without change.

    Guards backward-compatibility: a protocol that does not declare modules
    must compile and verify identically to before ADR 041.
    """
    protocol = _base_protocol()
    result = verify_protocol(protocol)
    assert result.passed


def test_task_declared_module_resolves():
    protocol = _base_protocol(modules=[Module(module_id="api", paths=["services/api"])])
    task = Task(id="t1", spec="change the API", module_id="api")

    assert protocol.resolve_module(task.module_id) is protocol.modules[0]


def test_task_unknown_module_is_refused_with_available_names():
    protocol = _base_protocol(
        modules=[
            Module(module_id="api", paths=["services/api"]),
            Module(module_id="web", paths=["services/web"]),
        ]
    )
    task = Task(id="t1", spec="change the API", module_id="missing")

    with pytest.raises(ValueError, match="Unknown module 'missing'") as error:
        protocol.resolve_module(task.module_id)
    assert "api, web" in str(error.value)


def test_task_without_module_remains_unscoped():
    protocol = _base_protocol()
    task = Task(id="t1", spec="change the repository")

    assert protocol.resolve_module(task.module_id) is None


def test_modules_empty_modules_list_passes():
    """An explicit empty modules list is the same as omitting the field."""
    protocol = _base_protocol(modules=[])
    result = verify_protocol(protocol)
    assert result.passed


def test_modules_two_valid_modules_passes():
    """Two well-formed non-overlapping modules pass validation."""
    modules = [
        Module(
            module_id="core",
            paths=["packages/snodo-core"],
            validators=["v1"],
        ),
        Module(
            module_id="foundation",
            paths=["packages/snodo-foundation"],
            validators=["v2"],
        ),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)
    assert result.passed
    assert not result.errors


def test_modules_duplicate_module_ids_raises():
    """Two modules with the same identifier raise MalformedModuleDeclarationError.

    The error message must name the offending identifier.
    """
    modules = [
        Module(module_id="core", paths=["packages/snodo-core"]),
        Module(module_id="core", paths=["packages/snodo-foundation"]),
    ]
    protocol = _base_protocol(modules=modules)
    verifier = ProtocolVerifier(protocol)

    with pytest.raises(MalformedModuleDeclarationError):
        verifier.check_modules()

    # The error message must name 'core'.
    assert any("core" in e for e in verifier.errors)


def test_modules_duplicate_module_ids_via_verify():
    """Duplicate module IDs surface as a failed VerificationResult."""
    modules = [
        Module(module_id="dup", paths=["packages/a"]),
        Module(module_id="dup", paths=["packages/b"]),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)
    assert not result.passed
    assert any("dup" in e for e in result.errors)


def test_modules_unknown_validator_reference_raises():
    """A module that references an undeclared validator raises MalformedModuleDeclarationError.

    The error message must name the unknown validator identifier and the
    module that referenced it.
    """
    modules = [
        Module(
            module_id="engine",
            paths=["packages/snodo-engine"],
            validators=["v1", "nonexistent_validator"],
        ),
    ]
    protocol = _base_protocol(modules=modules)
    verifier = ProtocolVerifier(protocol)

    with pytest.raises(MalformedModuleDeclarationError):
        verifier.check_modules()

    assert any("nonexistent_validator" in e for e in verifier.errors)
    assert any("engine" in e for e in verifier.errors)


def test_modules_unknown_validator_via_verify():
    """Unknown validator reference surfaces as a failed VerificationResult."""
    modules = [
        Module(
            module_id="mcp",
            paths=["packages/snodo-mcp"],
            validators=["ghost_validator"],
        ),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)
    assert not result.passed
    assert any("ghost_validator" in e for e in result.errors)
    assert any("mcp" in e for e in result.errors)


def test_modules_overlapping_paths_is_warning_not_error():
    """Overlapping paths between modules produce a warning, not an error.

    Per ADR 041: overlap is ambiguity, not a safety violation.  The verifier
    warns and names both modules rather than refusing to compile.
    """
    modules = [
        Module(module_id="docs", paths=["docs"]),
        Module(module_id="core", paths=["docs/decisions"]),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)

    assert result.passed, f"Expected pass but got errors: {result.errors}"
    assert any("docs" in w and "core" in w for w in result.warnings), (
        f"Expected overlap warning naming both modules; got: {result.warnings}"
    )


def test_modules_identical_paths_is_warning_not_error():
    """Identical paths between two modules produce a warning, not an error."""
    modules = [
        Module(module_id="alpha", paths=["packages/shared"]),
        Module(module_id="beta", paths=["packages/shared"]),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)

    assert result.passed
    assert any("alpha" in w or "beta" in w for w in result.warnings)


def test_modules_module_with_valid_validators_passes():
    """A module referencing only declared validators passes validation."""
    modules = [
        Module(
            module_id="tools",
            paths=["packages/snodo-tools"],
            validators=["v1", "v2"],
        ),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)
    assert result.passed


def test_modules_multiple_errors_all_reported():
    """Multiple module declaration errors are all collected in the error message."""
    modules = [
        # Duplicate id AND unknown validator
        Module(module_id="dup", paths=["packages/a"], validators=["missing_v"]),
        Module(module_id="dup", paths=["packages/b"]),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)

    assert not result.passed
    # Both the duplicate id and the unknown validator must appear in errors.
    combined = " ".join(result.errors)
    assert "dup" in combined
    assert "missing_v" in combined


def test_modules_error_messages_no_wf6_reference():
    """Malformed module declaration errors contain no WF6 reference.

    Per the refactoring: module declaration checks are schema validation,
    not governance invariants. Error messages must not reference WF6.
    """
    modules = [
        Module(module_id="bad", paths=["packages/bad"], validators=["unknown_v"]),
    ]
    protocol = _base_protocol(modules=modules)
    result = verify_protocol(protocol)

    assert not result.passed
    combined_errors = " ".join(result.errors)
    combined_warnings = " ".join(result.warnings)

    # No WF6 in error messages
    assert "WF6" not in combined_errors, (
        f"Error messages must not reference WF6; got: {combined_errors}"
    )
    # No WF6 in warning messages
    assert "WF6" not in combined_warnings, (
        f"Warning messages must not reference WF6; got: {combined_warnings}"
    )
    # Error message names the offending module
    assert "bad" in combined_errors, (
        f"Error message must name the offending module 'bad'; got: {combined_errors}"
    )
    # Error message is plain and descriptive
    assert "malformed" in combined_errors.lower(), (
        f"Error message should describe the module as malformed; got: {combined_errors}"
    )


def _minimal_plan(intent_ref=None):
    return Plan.from_dict({
        "name": "test",
        "intent": "test intent",
        **({"intent_ref": intent_ref} if intent_ref is not None else {}),
        "waves": [{"id": 1, "tasks": ["task-1"]}],
    })


def test_plan_without_intent_ref_passes_without_intent_store(tmp_path):
    result = verify_plan(_minimal_plan(), workspace_root=tmp_path)
    assert not any("Intent" in error for error in result.errors)


def test_plan_with_existing_intent_ref_passes(tmp_path):
    intent_id = "int_abcdef"
    record_dir = tmp_path / ".snodo" / "intents" / intent_id
    record_dir.mkdir(parents=True)
    (record_dir / "intent.json").write_text(
        '{"id":"int_abcdef","text":"test intent"}', encoding="utf-8"
    )

    result = verify_plan(_minimal_plan(intent_id), workspace_root=tmp_path)
    assert not any("Intent" in error for error in result.errors)


def test_plan_with_missing_intent_ref_fails_naming_id(tmp_path):
    result = verify_plan(_minimal_plan("int_abcdef"), workspace_root=tmp_path)
    assert result.errors == ["Intent not found: int_abcdef"]


def test_plan_malformed_intent_ref_reports_parse_error_without_crashing(tmp_path):
    plan = Plan.from_dict({
        "name": "test", "intent": "test intent", "intent_ref": "not-an-id",
        "waves": [{"id": 1, "tasks": ["task-1"]}],
    })
    result = verify_plan(plan, workspace_root=tmp_path)
    assert any("Invalid intent_ref" in error for error in result.errors)
    assert not any("Intent not found" in error for error in result.errors)


def test_verify_plan_resolves_workspace_roots_once_for_multiple_tasks(tmp_path, monkeypatch):
    import snodo.infrastructure.worktree as worktree

    root = tmp_path / "repo"
    plan_dir = root / ".snodo" / "plans" / "plan"
    plan_dir.mkdir(parents=True)
    for wave_id, task_ids in ((1, ("task-1", "task-2")), (2, ("task-3",))):
        wave_dir = plan_dir / f"wave_{wave_id}"
        wave_dir.mkdir()
        for task_id in task_ids:
            (wave_dir / f"{task_id}_task.md").write_text(
                "Use the existing contract in `src/missing.py`.\n", encoding="utf-8"
            )
    plan = Plan.from_dict({
        "name": "test",
        "intent": "test intent",
        "waves": [
            {"id": 1, "tasks": ["task-1", "task-2"]},
            {"id": 2, "tasks": ["task-3"]},
        ],
    })
    lookups = []
    original_workspace_roots = worktree.workspace_roots

    def count_workspace_roots(project_root):
        lookups.append(project_root)
        return original_workspace_roots(project_root)

    monkeypatch.setattr(worktree, "workspace_roots", count_workspace_roots)

    result = verify_plan(plan, plan_dir=plan_dir, workspace_root=root)

    assert lookups == [str(root)]
    assert result.passed is False
    assert result.errors == [
        "Missing referenced path in spec task-1: src/missing.py",
        "Missing referenced path in spec task-2: src/missing.py",
        "Missing referenced path in spec task-3: src/missing.py",
    ]
    assert result.warnings == [
        "Possible same-wave file overlap in wave 1: tasks 'task-1' and 'task-2' "
        "both cite 'src/missing.py'. This is based on plan-time citations and may "
        "not reflect the files either task will actually change."
    ]


def _write_spec_plan(tmp_path, waves, specs, statuses=None):
    root = tmp_path / "repo"
    plan_dir = root / ".snodo" / "plans" / "plan"
    plan_dir.mkdir(parents=True)
    for wave_id in {wave["id"] for wave in waves}:
        (plan_dir / f"wave_{wave_id}").mkdir()
    for task_id, wave_id, text in specs:
        (plan_dir / f"wave_{wave_id}" / f"{task_id}_task.md").write_text(
            text, encoding="utf-8"
        )
    status_data = {
        "tasks": {
            task_id: {"status": status}
            for task_id, status in (statuses or {}).items()
        }
    }
    plan = Plan.from_dict(
        {
            "name": "test",
            "intent": "test intent",
            "waves": waves,
        },
        status_data,
    )
    return plan, plan_dir, root


def test_verify_plan_skips_missing_paths_in_completed_task_spec(tmp_path):
    plan, plan_dir, root = _write_spec_plan(
        tmp_path,
        [{"id": 1, "tasks": ["1.1_done"]}],
        [("1.1_done", 1, "Update `src/removed.py`.\n")],
        statuses={"1.1_done": "completed"},
    )

    result = verify_plan(plan, plan_dir=plan_dir, workspace_root=root)

    assert result.passed
    assert result.errors == []


@pytest.mark.parametrize("status", ["pending", "blocked"])
def test_verify_plan_checks_missing_paths_in_incomplete_task_spec(tmp_path, status):
    plan, plan_dir, root = _write_spec_plan(
        tmp_path,
        [{"id": 1, "tasks": ["1.1_open"]}],
        [("1.1_open", 1, "Update `src/removed.py`.\n")],
        statuses={"1.1_open": status},
    )

    result = verify_plan(plan, plan_dir=plan_dir, workspace_root=root)

    assert not result.passed
    assert result.errors == [
        "Missing referenced path in spec 1.1_open: src/removed.py"
    ]


def test_verify_plan_keeps_path_created_by_completed_task_for_later_task(tmp_path):
    plan, plan_dir, root = _write_spec_plan(
        tmp_path,
        [
            {"id": 1, "tasks": ["1.1_creator"]},
            {"id": 2, "depends_on": [1], "tasks": ["2.1_reader"]},
        ],
        [
            ("1.1_creator", 1, "Create `src/generated.py` as a new module.\n"),
            ("2.1_reader", 2, "Use `src/generated.py`.\n"),
        ],
        statuses={"1.1_creator": "completed", "2.1_reader": "pending"},
    )

    result = verify_plan(plan, plan_dir=plan_dir, workspace_root=root)

    assert result.passed
    assert result.errors == []


def test_verify_plan_still_checks_missing_spec_for_completed_task(tmp_path):
    plan, plan_dir, root = _write_spec_plan(
        tmp_path,
        [{"id": 1, "tasks": ["1.1_done"]}],
        [],
        statuses={"1.1_done": "completed"},
    )

    result = verify_plan(plan, plan_dir=plan_dir, workspace_root=root)

    assert not result.passed
    assert "Missing spec: 1.1_done" in result.errors
