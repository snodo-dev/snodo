"""Comprehensive tests for protocol syntax models.

Tests cover:
- Valid protocol examples
- Invalid protocol examples (validation failures)
- Edge cases
- 100% code coverage
"""

import pytest
from pydantic import ValidationError
from snodo.infrastructure.config import REASONING_EFFORT_LEVELS
from snodo.compiler.models import (
    EVALUATION_PHASES,
    Constraint,
    DisagreementPolicy,
    Mode,
    Module,
    Protocol,
    Role,
    Severity,
    Validator,
)

# ========== VALID PROTOCOL EXAMPLES ==========

def test_minimal_valid_protocol():
    """Test 1: Minimal valid protocol with required fields only."""
    protocol = Protocol(
        protocol_id="minimal_proto",
        name="Minimal Protocol",
        modes=[Mode(
            mode_id="start",
            name="Start Mode"
        )],
        validators=[Validator(
            validator_id="val1",
            validator_type="security"
        )],
        initial_mode="start"
    )
    assert protocol.protocol_id == "minimal_proto"
    assert len(protocol.modes) == 1
    assert len(protocol.validators) == 1
    assert protocol.disagreement_policy == DisagreementPolicy.UNANIMOUS
    assert protocol.queue.non_blocking is False
    assert protocol.queue.parallel_runs == 1


def test_model_selection_is_optional_and_parsed():
    base = dict(
        protocol_id="model_selection_proto", name="Model Selection",
        modes=[Mode(mode_id="start", name="Start")],
        validators=[Validator(validator_id="val1", validator_type="security")],
        initial_mode="start",
    )
    without = Protocol(**base)
    assert without.model_selection is None

    protocol = Protocol(**base, model_selection={
        "selector": "jev", "objective": "quality",
        "applied_to": ["coder", "validators"], "scorer": "shadow",
    })
    assert protocol.model_selection.selector == "jev"
    assert protocol.model_selection.objective == "quality"
    assert protocol.model_selection.applied_to == ["coder", "validators"]
    assert protocol.model_selection.scorer == "shadow"


def test_model_selection_defaults_and_strict_validation():
    base = dict(
        protocol_id="model_selection_proto", name="Model Selection",
        modes=[Mode(mode_id="start", name="Start")],
        validators=[Validator(validator_id="val1", validator_type="security")],
        initial_mode="start",
    )
    selection = Protocol(**base, model_selection={"selector": "jev"}).model_selection
    assert selection.objective == "balanced"
    assert selection.applied_to == []
    assert selection.scorer == "off"
    with pytest.raises(ValidationError, match="Extra inputs") as exc:
        Protocol(**base, model_selection={"selector": "jev", "mystery": True})
    assert "mystery" in str(exc.value)
    for field, value in [("selector", "other"), ("objective", "cheap"),
                         ("applied_to", ["planner"]), ("scorer", "on")]:
        with pytest.raises(ValidationError) as exc:
            Protocol(**base, model_selection={"selector": "jev", field: value})
        message = str(exc.value)
        assert field in message
        assert (value[0] if isinstance(value, list) else value) in message


def test_queue_settings_are_parsed():
    protocol = Protocol(
        protocol_id="queued_proto",
        name="Queued Protocol",
        modes=[Mode(mode_id="start", name="Start Mode")],
        validators=[Validator(validator_id="val1", validator_type="security")],
        initial_mode="start",
        queue={"non_blocking": True, "parallel_runs": 3},
    )

    assert protocol.queue.non_blocking is True
    assert protocol.queue.parallel_runs == 3


@pytest.mark.parametrize("parallel_runs", [0, -1])
def test_queue_parallel_runs_must_be_positive(parallel_runs):
    with pytest.raises(ValidationError, match="parallel_runs"):
        Protocol(
            protocol_id="queued_proto",
            name="Queued Protocol",
            modes=[Mode(mode_id="start", name="Start Mode")],
            validators=[Validator(validator_id="val1", validator_type="security")],
            initial_mode="start",
            queue={"parallel_runs": parallel_runs},
        )


def test_queue_settings_reject_unknown_keys():
    with pytest.raises(ValidationError, match="unknown_setting"):
        Protocol(
            protocol_id="queued_proto",
            name="Queued Protocol",
            modes=[Mode(mode_id="start", name="Start Mode")],
            validators=[Validator(validator_id="val1", validator_type="security")],
            initial_mode="start",
            queue={"unknown_setting": True},
        )


def test_full_featured_protocol():
    """Test 2: Full protocol with all features."""
    protocol = Protocol(
        protocol_id="full_proto",
        name="Full Featured Protocol",
        version="2.0.0",
        modes=[
            Mode(
                mode_id="plan",
                name="Planning",
                tools=["tool1", "tool2"],
                transitions={"next": "impl"},
                validators=["val1"],
                constraints=[Constraint(
                    constraint_id="c1",
                    description="Test constraint",
                    expression="true"
                )]
            ),
            Mode(
                mode_id="impl",
                name="Implementation",
                tools=["tool3"]
            )
        ],
        roles=[Role(
            role_id="dev",
            name="Developer",
            permissions=["code", "test"],
            responsibilities=["implement", "test"]
        )],
        validators=[
            Validator(
                validator_id="val1",
                validator_type="architecture",
                criteria=["modularity", "separation"],
                constraints=[Constraint(
                    constraint_id="c2",
                    description="Arch constraint",
                    expression="is_modular()"
                )]
            )
        ],
        disagreement_policy=DisagreementPolicy.MAJORITY,
        initial_mode="plan",
        global_constraints=[Constraint(
            constraint_id="gc1",
            description="Global constraint",
            expression="complexity() < 10",
            severity=Severity.WARN
        )],
        metadata={"author": "test"}
    )
    assert protocol.version == "2.0.0"
    assert protocol.disagreement_policy == DisagreementPolicy.MAJORITY
    assert len(protocol.global_constraints) == 1


def test_multi_mode_workflow():
    """Test 3: Protocol with complex mode transitions."""
    protocol = Protocol(
        protocol_id="workflow",
        name="Workflow Protocol",
        modes=[
            Mode(mode_id="draft", name="Draft", transitions={"submit": "review"}),
            Mode(mode_id="review", name="Review", transitions={"approve": "done", "reject": "draft"}),
            Mode(mode_id="done", name="Done")
        ],
        validators=[Validator(validator_id="v1", validator_type="conventions")],
        initial_mode="draft"
    )
    assert len(protocol.modes) == 3
    draft_mode = protocol.get_mode("draft")
    assert draft_mode is not None
    assert draft_mode.transitions["submit"] == "review"


def test_all_disagreement_policies():
    """Test 4: Protocol with each disagreement policy."""
    for policy in DisagreementPolicy:
        protocol = Protocol(
            protocol_id=f"proto_{policy.value}",
            name=f"Protocol {policy.value}",
            modes=[Mode(mode_id="m1", name="Mode")],
            validators=[Validator(validator_id="v1", validator_type="security")],
            initial_mode="m1",
            disagreement_policy=policy
        )
        assert protocol.disagreement_policy == policy


def test_multiple_validators_and_constraints():
    """Test 5: Protocol with multiple validators and constraints."""
    protocol = Protocol(
        protocol_id="multi_val",
        name="Multi Validator",
        modes=[Mode(mode_id="m1", name="Mode", validators=["v1", "v2", "v3"])],
        validators=[
            Validator(validator_id="v1", validator_type="security"),
            Validator(validator_id="v2", validator_type="architecture"),
            Validator(validator_id="v3", validator_type="conventions")
        ],
        initial_mode="m1"
    )
    assert len(protocol.validators) == 3
    assert all(v.validator_id in ["v1", "v2", "v3"] for v in protocol.validators)


# ========== INVALID PROTOCOL EXAMPLES ==========

def test_empty_protocol_id():
    """Test 6: Protocol with empty ID (invalid)."""
    with pytest.raises(ValidationError, match="protocol_id cannot be empty"):
        Protocol(
            protocol_id="",
            name="Invalid",
            modes=[Mode(mode_id="m1", name="Mode")],
            validators=[Validator(validator_id="v1", validator_type="security")],
            initial_mode="m1"
        )


def test_no_modes():
    """Test 7: Protocol with no modes (invalid)."""
    with pytest.raises(ValidationError):
        Protocol(
            protocol_id="no_modes",
            name="No Modes",
            modes=[],  # Empty list violates min_length=1
            validators=[Validator(validator_id="v1", validator_type="security")],
            initial_mode="m1"
        )


def test_no_validators():
    """Test 8: Protocol with no validators (invalid)."""
    with pytest.raises(ValidationError):
        Protocol(
            protocol_id="no_validators",
            name="No Validators",
            modes=[Mode(mode_id="m1", name="Mode")],
            validators=[],  # Empty list violates min_length=1
            initial_mode="m1"
        )


def test_duplicate_mode_ids():
    """Test 9: Protocol with duplicate mode IDs (invalid)."""
    with pytest.raises(ValidationError, match="mode IDs must be unique"):
        Protocol(
            protocol_id="dup_modes",
            name="Duplicate Modes",
            modes=[
                Mode(mode_id="same", name="Mode 1"),
                Mode(mode_id="same", name="Mode 2")
            ],
            validators=[Validator(validator_id="v1", validator_type="security")],
            initial_mode="same"
        )


def test_duplicate_validator_ids():
    """Test 10: Protocol with duplicate validator IDs (invalid)."""
    with pytest.raises(ValidationError, match="validator IDs must be unique"):
        Protocol(
            protocol_id="dup_vals",
            name="Duplicate Validators",
            modes=[Mode(mode_id="m1", name="Mode")],
            validators=[
                Validator(validator_id="same", validator_type="security"),
                Validator(validator_id="same", validator_type="architecture")
            ],
            initial_mode="m1"
        )


# ========== COMPONENT TESTS ==========

def test_mode_empty_id():
    """Test mode with empty ID."""
    with pytest.raises(ValidationError, match="mode_id cannot be empty"):
        Mode(mode_id="", name="Invalid Mode")


def test_mode_invalid_transitions():
    """Test mode with empty transition event/target."""
    with pytest.raises(ValidationError, match="transitions must have non-empty"):
        Mode(
            mode_id="m1",
            name="Mode",
            transitions={"": "target"}
        )


def test_validator_accepts_any_type():
    """Validator type is now open (7.20) — any string accepted."""
    v = Validator(
        validator_id="v1",
        validator_type="custom_my_checker"
    )
    assert v.validator_type == "custom_my_checker"


def test_validator_scope_defaults_to_task_and_accepts_wave():
    """Validator scope is task by default and can target its containing wave."""
    existing = Validator(validator_id="existing", validator_type="security")
    wave_validator = Validator(
        validator_id="architecture",
        validator_type="architecture",
        scope="wave",
    )

    assert existing.scope == "task"
    assert wave_validator.scope == "wave"


def test_validator_plugin_tools_accept_names_and_options():
    validator = Validator(
        validator_id="judge",
        validator_type="security",
        validator_tools=["scan", {"name": "score", "options": {"threshold": 0.8}}],
    )
    assert validator.validator_tools[0] == "scan"
    assert validator.validator_tools[1].name == "score"
    assert validator.validator_tools[1].options == {"threshold": 0.8}


@pytest.mark.parametrize(
    "tools",
    [["  "], [{"name": " "}], [{"name": "scan", "options": []}], [42], [{"name": "scan", "other": 1}]],
)
def test_validator_plugin_tools_reject_malformed_entries(tools):
    with pytest.raises(ValidationError, match="validator_tools"):
        Validator(validator_id="judge", validator_type="security", validator_tools=tools)


def test_constraint_invalid_id():
    """Test constraint with invalid ID."""
    with pytest.raises(ValidationError, match="constraint_id must be alphanumeric"):
        Constraint(
            constraint_id="invalid@id!",
            description="Test",
            expression="true"
        )


def test_role_empty_id():
    """Test role with empty ID."""
    with pytest.raises(ValidationError, match="role_id cannot be empty"):
        Role(role_id="", name="Invalid Role")


# ========== UTILITY METHOD TESTS ==========

def test_get_mode():
    """Test Protocol.get_mode() method."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[
            Mode(mode_id="m1", name="Mode 1"),
            Mode(mode_id="m2", name="Mode 2")
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )
    assert protocol.get_mode("m1").name == "Mode 1"
    assert protocol.get_mode("m2").name == "Mode 2"
    assert protocol.get_mode("nonexistent") is None


def test_get_validator():
    """Test Protocol.get_validator() method."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[
            Validator(validator_id="v1", validator_type="security"),
            Validator(validator_id="v2", validator_type="architecture")
        ],
        initial_mode="m1"
    )
    assert protocol.get_validator("v1").validator_type == "security"
    assert protocol.get_validator("v2").validator_type == "architecture"
    assert protocol.get_validator("nonexistent") is None


def test_get_role():
    """Test Protocol.get_role() method."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        roles=[Role(role_id="r1", name="Role 1")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )
    assert protocol.get_role("r1").name == "Role 1"
    assert protocol.get_role("nonexistent") is None


# ========== IMMUTABILITY TESTS ==========

def test_protocol_immutability():
    """Test that Protocol instances are frozen."""
    protocol = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )
    with pytest.raises(ValidationError):
        protocol.name = "Modified"


def test_mode_immutability():
    """Test that Mode instances are frozen."""
    mode = Mode(mode_id="m1", name="Mode")
    with pytest.raises(ValidationError):
        mode.name = "Modified"


def test_validator_immutability():
    """Test that Validator instances are frozen."""
    validator = Validator(validator_id="v1", validator_type="security")
    with pytest.raises(ValidationError):
        validator.validator_type = "architecture"


# ========== YAML INTEGRATION TEST ==========

def test_yaml_roundtrip():
    """Test loading and dumping protocol from/to YAML."""
    protocol_dict = {
        "protocol_id": "yaml_test",
        "name": "YAML Test",
        "modes": [{"mode_id": "m1", "name": "Mode"}],
        "validators": [{"validator_id": "v1", "validator_type": "security"}],
        "initial_mode": "m1"
    }

    protocol = Protocol(**protocol_dict)
    assert protocol.protocol_id == "yaml_test"

    # Convert back to dict
    output_dict = protocol.model_dump()
    assert output_dict["protocol_id"] == "yaml_test"
    assert output_dict["disagreement_policy"] == "unanimous"


# ========== COVERAGE COMPLETENESS TESTS ==========

def test_all_severity_levels():
    """Test all Severity enum values."""
    assert Severity.PASS == "pass"
    assert Severity.WARN == "warn"
    assert Severity.BLOCKER == "blocker"


def test_disagreement_policy_enum_values():
    """Test all DisagreementPolicy enum values."""
    assert DisagreementPolicy.UNANIMOUS == "unanimous"
    assert DisagreementPolicy.MAJORITY == "majority"
    assert DisagreementPolicy.QUORUM == "quorum"
    assert DisagreementPolicy.ANY == "any"


def test_constraint_default_severity():
    """Test Constraint with default severity."""
    c = Constraint(
        constraint_id="c1",
        description="Test",
        expression="true"
    )
    assert c.severity == Severity.BLOCKER


def test_validator_default_severity_cap():
    """Test Validator with default severity cap (None = no cap)."""
    v = Validator(
        validator_id="v1",
        validator_type="architecture"
    )
    assert v.severity_cap is None


def test_validator_decision_shortlist_is_optional_and_validated():
    validator = Validator(validator_id="v1", validator_type="security")
    assert validator.decision_shortlist_path is None
    assert validator.decision_shortlist_limit is None
    configured = Validator(validator_id="v1", validator_type="security", decision_shortlist_path="docs/decisions", decision_shortlist_limit=10)
    assert configured.decision_shortlist_path == "docs/decisions"
    assert configured.decision_shortlist_limit == 10
    for value in ("", "   "):
        with pytest.raises(ValidationError, match="decision_shortlist_path"):
            Validator(validator_id="v1", validator_type="security", decision_shortlist_path=value)
    for value in (0, 101):
        with pytest.raises(ValidationError, match="decision_shortlist_limit"):
            Validator(validator_id="v1", validator_type="security", decision_shortlist_limit=value)


def test_validator_default_max_tool_turns_is_none():
    """Validator carries no reading-budget override by default; the engine
    falls back to the configured llm.validator.max_tool_turns."""
    v = Validator(
        validator_id="v1",
        validator_type="architecture"
    )
    assert v.max_tool_turns is None


def test_validator_check_tool_access_defaults_off_and_round_trips():
    v = Validator(validator_id="v1", validator_type="architecture")

    assert v.check_tool_access is False
    assert Validator.model_validate(v.model_dump()).check_tool_access is False


def test_validator_can_declare_check_tool_access():
    v = Validator(
        validator_id="v1",
        validator_type="architecture",
        check_tool_access=True,
    )

    assert v.check_tool_access is True
    assert v.model_dump()["check_tool_access"] is True


def test_validator_declares_own_max_tool_turns():
    v = Validator(
        validator_id="architecture",
        validator_type="architecture",
        max_tool_turns=6,
    )
    assert v.max_tool_turns == 6


def test_validator_max_tool_turns_out_of_bounds_rejected():
    with pytest.raises(ValidationError):
        Validator(
            validator_id="architecture",
            validator_type="architecture",
            max_tool_turns=0,
        )


def test_quality_validator_allows_severity_cap():
    """Quality validator can specify severity_cap (§4.1 expressiveness)."""
    v = Validator(
        validator_id="quality",
        validator_type="quality",
        severity_cap=Severity.WARN,
    )
    assert v.severity_cap == Severity.WARN


def test_protocol_default_version():
    """Test Protocol with default version."""
    p = Protocol(
        protocol_id="test",
        name="Test",
        modes=[Mode(mode_id="m1", name="Mode")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="m1"
    )
    assert p.version == "1.0.0"


# ========== EVALUATION PHASE ENUM TESTS ==========

def test_evaluation_phases_constant():
    """EVALUATION_PHASES contains expected phases."""
    assert EVALUATION_PHASES == {"pre_execute", "post_execute", "mode_transition"}


def test_valid_evaluation_phases():
    """All valid phases are accepted."""
    for phase in EVALUATION_PHASES:
        v = Validator(validator_id="v1", validator_type="security", evaluation_phase=phase)
        assert v.evaluation_phase == phase


def test_invalid_evaluation_phase_rejected():
    """Invalid evaluation_phase raises ValidationError."""
    with pytest.raises(ValidationError, match="evaluation_phase must be one of"):
        Validator(validator_id="v1", validator_type="security", evaluation_phase="mid_execute")


def test_empty_evaluation_phase_rejected():
    """Empty evaluation_phase raises ValidationError."""
    with pytest.raises(ValidationError, match="evaluation_phase must be one of"):
        Validator(validator_id="v1", validator_type="security", evaluation_phase="")


def test_default_evaluation_phase():
    """Default evaluation_phase is pre_execute."""
    v = Validator(validator_id="v1", validator_type="security")
    assert v.evaluation_phase == "pre_execute"


# ========== auto_merge configuration ==========

def _auto_merge_protocol(execution_auto_merge=False, mode_auto_merge=None):
    from snodo.compiler.models import ExecutionConfig
    return Protocol(
        protocol_id="auto",
        name="Auto Merge Protocol",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit"],
                validators=["v1"],
                auto_merge=mode_auto_merge,
            )
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="producer",
        execution=ExecutionConfig(auto_merge=execution_auto_merge),
    )


def test_auto_merge_defaults_off():
    """auto_merge defaults to False: a completed task does not auto-merge."""
    p = _auto_merge_protocol()
    assert p.execution.auto_merge is False
    assert p.auto_merge_enabled("producer") is False


def test_auto_merge_protocol_on():
    """Protocol-level auto_merge=True enables merging for a mode without override."""
    p = _auto_merge_protocol(execution_auto_merge=True)
    assert p.auto_merge_enabled("producer") is True


def test_auto_merge_mode_override_on():
    """A mode can opt in even when the protocol default is off."""
    p = _auto_merge_protocol(execution_auto_merge=False, mode_auto_merge=True)
    assert p.auto_merge_enabled("producer") is True


def test_auto_merge_mode_override_off():
    """A mode can opt out even when the protocol default is on."""
    p = _auto_merge_protocol(execution_auto_merge=True, mode_auto_merge=False)
    assert p.auto_merge_enabled("producer") is False


def test_delivery_mode_overrides_protocol_delivery():
    from snodo.compiler.models import ExecutionConfig
    base = _auto_merge_protocol(execution_auto_merge=False)
    p = Protocol(
        protocol_id=base.protocol_id, name=base.name,
        modes=[Mode(mode_id="producer", name="Producer", tools=["edit"], validators=["v1"], delivery="local_merge")],
        validators=base.validators, initial_mode=base.initial_mode,
        execution=ExecutionConfig(delivery="local_merge"),
    )
    assert p.delivery_for("producer") == "local_merge"


@pytest.mark.parametrize(("legacy", "expected"), [(True, "local_merge"), (False, "leave_unmerged")])
def test_auto_merge_maps_to_delivery(legacy, expected):
    p = _auto_merge_protocol(execution_auto_merge=legacy)
    assert p.delivery_for("producer") == expected
    assert p.auto_merge_enabled("producer") is (legacy is True)


def test_delivery_and_auto_merge_conflict():
    from pydantic import ValidationError
    from snodo.compiler.models import ExecutionConfig
    base = _auto_merge_protocol()
    with pytest.raises(ValidationError, match="cannot both be set"):
        Protocol(
            protocol_id=base.protocol_id, name=base.name, modes=base.modes,
            validators=base.validators, initial_mode=base.initial_mode,
            execution=ExecutionConfig(delivery="local_merge", auto_merge=True),
        )


def test_push_branch_delivery_is_accepted():
    from snodo.compiler.models import ExecutionConfig
    base = _auto_merge_protocol()
    p = Protocol(protocol_id=base.protocol_id, name=base.name, modes=base.modes,
                 validators=base.validators, initial_mode=base.initial_mode,
                 execution=ExecutionConfig(delivery="push_branch"))
    assert p.delivery_for("producer") == "push_branch"
    assert p.auto_merge_enabled("producer")


def test_change_request_delivery_is_accepted_at_protocol_and_mode_level():
    from snodo.compiler.models import ExecutionConfig
    base = _auto_merge_protocol()
    protocol = Protocol(
        protocol_id=base.protocol_id, name=base.name, modes=base.modes,
        validators=base.validators, initial_mode=base.initial_mode,
        execution=ExecutionConfig(delivery="change_request"),
    )
    assert protocol.delivery_for("producer") == "change_request"
    mode_protocol = Protocol(
        protocol_id=base.protocol_id, name=base.name,
        modes=[Mode(mode_id="producer", name="Producer", delivery="change_request")],
        validators=base.validators, initial_mode=base.initial_mode,
    )
    assert mode_protocol.delivery_for("producer") == "change_request"
    assert mode_protocol.auto_merge_enabled("producer")


# ========== per-mode max_recovery_depth configuration ==========

def _recovery_depth_protocol(execution_depth=3, mode_depth=None):
    from snodo.compiler.models import ExecutionConfig
    return Protocol(
        protocol_id="rec_depth",
        name="Recovery Depth Protocol",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit"],
                validators=["v1"],
                max_recovery_depth=mode_depth,
            )
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="producer",
        execution=ExecutionConfig(max_recovery_depth=execution_depth),
    )


def test_max_recovery_depth_defaults_to_protocol():
    """Silent mode inherits protocol execution.max_recovery_depth."""
    p = _recovery_depth_protocol(execution_depth=3, mode_depth=None)
    assert p.max_recovery_depth_for("producer") == 3


def test_max_recovery_depth_mode_override():
    """Mode-level max_recovery_depth overrides protocol-level setting."""
    p = _recovery_depth_protocol(execution_depth=3, mode_depth=1)
    assert p.max_recovery_depth_for("producer") == 1


# ========== per-mode concurrency configuration ==========

def _concurrency_protocol(execution_concurrency=1, mode_concurrency=None, coder_config_concurrency=None):
    from snodo.compiler.models import ExecutionConfig
    coder_config = {}
    if coder_config_concurrency is not None:
        coder_config["concurrency"] = coder_config_concurrency
    return Protocol(
        protocol_id="conc_proto",
        name="Concurrency Protocol",
        modes=[
            Mode(
                mode_id="producer",
                name="Producer",
                tools=["edit"],
                validators=["v1"],
                concurrency=mode_concurrency,
                coder_config=coder_config,
            )
        ],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="producer",
        execution=ExecutionConfig(concurrency=execution_concurrency),
    )


def test_concurrency_defaults_to_protocol():
    """Silent mode inherits protocol execution.concurrency (default 1)."""
    p = _concurrency_protocol(execution_concurrency=1, mode_concurrency=None)
    assert p.concurrency_for("producer") == 1


def test_concurrency_mode_override():
    """Mode-level concurrency overrides protocol-level setting."""
    p = _concurrency_protocol(execution_concurrency=1, mode_concurrency=4)
    assert p.concurrency_for("producer") == 4


def test_concurrency_coder_config_override():
    """coder_config['concurrency'] overrides when mode.concurrency is None."""
    p = _concurrency_protocol(execution_concurrency=1, mode_concurrency=None, coder_config_concurrency=3)
    assert p.concurrency_for("producer") == 3


def test_unknown_mode_field_rejected_by_compiler():
    """An unknown field on Mode is rejected by extra='forbid' instead of silently dropped."""
    with pytest.raises(ValidationError):
        Mode(mode_id="producer", name="Producer", unknown_ceiling_field=5)


# ========== MODULE MODEL TESTS (ADR 041) ==========

def _minimal_protocol_with_modules(modules):
    """Helper: build a minimal Protocol carrying the given modules list."""
    return Protocol(
        protocol_id="mod_test",
        name="Module Test Protocol",
        modes=[Mode(mode_id="start", name="Start")],
        validators=[Validator(validator_id="v1", validator_type="quality")],
        initial_mode="start",
        modules=modules,
    )


def test_module_minimal_valid():
    """A Module with only required fields constructs without error."""
    m = Module(module_id="core", paths=["packages/snodo-core"])
    assert m.module_id == "core"
    assert m.paths == ["packages/snodo-core"]
    assert m.decisions_path is None
    assert m.tooling == {}
    assert m.validators == []


def test_module_all_fields():
    """A Module with all optional fields carries them through."""
    m = Module(
        module_id="engine",
        paths=["packages/snodo-engine", "packages/snodo-engine/src"],
        decisions_path="docs/decisions/engine",
        tooling={"test_command": "uv run pytest packages/snodo-engine/"},
        validators=["v1"],
    )
    assert m.module_id == "engine"
    assert len(m.paths) == 2
    assert m.decisions_path == "docs/decisions/engine"
    assert m.tooling["test_command"] == "uv run pytest packages/snodo-engine/"
    assert m.validators == ["v1"]


def test_module_id_empty_raises():
    """An empty module_id raises ValidationError."""
    with pytest.raises(ValidationError):
        Module(module_id="", paths=["src/"])


def test_module_id_whitespace_raises():
    """A whitespace-only module_id raises ValidationError."""
    with pytest.raises(ValidationError):
        Module(module_id="   ", paths=["src/"])


def test_module_id_special_chars_raises():
    """A module_id with forbidden characters raises ValidationError."""
    with pytest.raises(ValidationError):
        Module(module_id="my module!", paths=["src/"])


def test_module_id_hyphen_underscore_allowed():
    """Hyphens and underscores are valid in module_id."""
    m = Module(module_id="my-module_123", paths=["src/"])
    assert m.module_id == "my-module_123"


def test_module_paths_empty_string_item_raises():
    """A path list containing an empty string raises ValidationError."""
    with pytest.raises(ValidationError):
        Module(module_id="core", paths=[""])


def test_module_paths_whitespace_item_raises():
    """A path list containing a whitespace string raises ValidationError."""
    with pytest.raises(ValidationError):
        Module(module_id="core", paths=["   "])


def test_module_is_immutable():
    """Module instances are frozen (immutable)."""
    m = Module(module_id="core", paths=["packages/core"])
    with pytest.raises(Exception):
        m.module_id = "other"  # type: ignore[misc]


def test_protocol_without_modules_unchanged():
    """A protocol without a modules list behaves identically to before ADR 041.

    This test guards backward-compatibility: the field is optional and defaults
    to an empty list; no existing protocol YAML needs updating.
    """
    p = Protocol(
        protocol_id="no_mod_proto",
        name="No Modules Protocol",
        modes=[Mode(mode_id="start", name="Start")],
        validators=[Validator(validator_id="v1", validator_type="quality")],
        initial_mode="start",
    )
    assert p.modules == []


def test_protocol_with_modules_round_trips():
    """A two-module protocol round-trips through model_dump/model_validate without loss."""
    modules = [
        Module(
            module_id="core",
            paths=["packages/snodo-core"],
            decisions_path="docs/decisions/core",
            tooling={"test_command": "uv run pytest packages/snodo-core/ -q"},
            validators=["v1"],
        ),
        Module(
            module_id="foundation",
            paths=["packages/snodo-foundation"],
            tooling={"test_command": "uv run pytest packages/snodo-foundation/ -q"},
        ),
    ]
    original = _minimal_protocol_with_modules(modules)

    # Round-trip: serialise to dict, reconstruct, compare field by field.
    data = original.model_dump()
    reconstructed = Protocol.model_validate(data)

    assert len(reconstructed.modules) == 2
    core = reconstructed.modules[0]
    assert core.module_id == "core"
    assert core.paths == ["packages/snodo-core"]
    assert core.decisions_path == "docs/decisions/core"
    assert core.tooling["test_command"] == "uv run pytest packages/snodo-core/ -q"
    assert core.validators == ["v1"]

    foundation = reconstructed.modules[1]
    assert foundation.module_id == "foundation"
    assert foundation.decisions_path is None
    assert foundation.validators == []


def test_protocol_modules_field_in_serialised_dict():
    """The modules field appears in model_dump() output when modules are declared."""
    m = Module(module_id="api", paths=["packages/api"])
    p = _minimal_protocol_with_modules([m])
    d = p.model_dump()
    assert "modules" in d
    assert len(d["modules"]) == 1
    assert d["modules"][0]["module_id"] == "api"


# ========== PLAN INTENT REFERENCE TESTS ==========


def test_plan_without_intent_ref_round_trips_unchanged():
    from snodo.compiler.models import Plan

    old_style = {"name": "Example", "intent": "Do the work", "waves": []}
    plan = Plan.from_dict(old_style)

    assert plan.intent_ref is None
    assert plan.to_dict() == old_style
    assert Plan.from_dict(plan.to_dict()).intent_ref is None


def test_plan_intent_ref_round_trips():
    from snodo.compiler.models import Plan

    plan = Plan.from_dict(
        {"name": "Example", "intent": "Do the work", "intent_ref": "int_a1b2c3", "waves": []}
    )

    assert plan.intent_ref == "int_a1b2c3"
    assert plan.to_dict()["intent_ref"] == "int_a1b2c3"
    assert Plan.from_dict(plan.to_dict()).intent_ref == "int_a1b2c3"


def test_plan_malformed_intent_ref_is_reported():
    from snodo.compiler.models import Plan

    plan = Plan.from_dict(
        {"name": "Example", "intent": "Do the work", "intent_ref": "intent-123", "waves": []}
    )

    assert plan.intent_ref is None
    assert any("intent_ref" in error for error in plan.parse_errors)


def test_old_style_plan_dict_is_unaffected():
    from snodo.compiler.models import Plan

    old_style = {"name": "Legacy", "intent": "Legacy intent", "waves": [{"id": 1, "tasks": ["task-1"]}]}
    plan = Plan.from_dict(old_style)

    assert plan.parse_errors == []
    assert plan.to_dict() == {
        "name": "Legacy",
        "intent": "Legacy intent",
        "waves": [{"id": 1, "depends_on": [], "tasks": ["task-1"]}],
    }


def _assert_validator_reasoning_effort_defaults_and_is_omitted():
    validator = Validator(validator_id="v1", validator_type="architecture")
    assert validator.reasoning_effort is None
    assert "reasoning_effort" not in validator.model_dump()


def _assert_validator_reasoning_effort_accepts(effort):
    validator = Validator(
        validator_id="v1", validator_type="architecture", reasoning_effort=effort
    )
    assert validator.reasoning_effort == effort
    assert validator.model_dump()["reasoning_effort"] == effort


def _assert_invalid_validator_reasoning_effort_names_allowed_values():
    with pytest.raises(ValidationError) as error:
        Validator(validator_id="v1", validator_type="architecture", reasoning_effort="extreme")
    message = str(error.value)
    for level in REASONING_EFFORT_LEVELS:
        assert level in message


def test_validator_reasoning_effort_defaults_and_validates():
    _assert_validator_reasoning_effort_defaults_and_is_omitted()
    for effort in REASONING_EFFORT_LEVELS:
        _assert_validator_reasoning_effort_accepts(effort)
    _assert_invalid_validator_reasoning_effort_names_allowed_values()


def test_validator_reasoning_effort_defaults_and_is_omitted_when_unset():
    _assert_validator_reasoning_effort_defaults_and_is_omitted()


@pytest.mark.parametrize("effort", REASONING_EFFORT_LEVELS)
def test_validator_reasoning_effort_accepts_every_level(effort):
    _assert_validator_reasoning_effort_accepts(effort)


def test_invalid_validator_reasoning_effort_names_allowed_values():
    _assert_invalid_validator_reasoning_effort_names_allowed_values()


# ========== execution.base_branch configuration ==========

def _base_branch_protocol(base_branch=None):
    execution = {} if base_branch is None else {"base_branch": base_branch}
    return Protocol(
        protocol_id="base_branch",
        name="Base Branch Protocol",
        modes=[Mode(mode_id="start", name="Start")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="start",
        execution=execution,
    )


@pytest.mark.parametrize("value", ["main", "current", "0" * 40, "release/1.2"])
def test_base_branch_parses_accepted_forms(value):
    p = _base_branch_protocol(value)
    assert p.execution.base_branch == value


def test_base_branch_defaults_to_unset():
    p = _base_branch_protocol()
    assert p.execution.base_branch is None


@pytest.mark.parametrize("value", ["", "main branch", " main", "main\n", "-main", "--option"])
def test_base_branch_rejects_invalid_values(value):
    with pytest.raises(ValidationError, match="a branch name, 'current', or a commit sha"):
        _base_branch_protocol(value)


def test_protocol_without_base_branch_loads_as_before():
    from snodo.compiler.models import ExecutionConfig
    p = Protocol(
        protocol_id="legacy",
        name="Legacy",
        modes=[Mode(mode_id="start", name="Start")],
        validators=[Validator(validator_id="v1", validator_type="security")],
        initial_mode="start",
    )
    assert p.execution == ExecutionConfig()
    assert p.execution.base_branch is None
    assert p.model_dump()["execution"]["base_branch"] is None
