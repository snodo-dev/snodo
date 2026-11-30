"""Branch-coverage tests for ConstraintEngine.evaluate() and _apply_failure().

Uses fake stubs — no real LLM or filesystem access.
"""

from unittest.mock import MagicMock

from snodo.compiler.models import Constraint, Protocol, Severity
from snodo.core.interfaces import Task
from snodo.engine.constraints import ConstraintEngine
from snodo.engine.loop import LoopState
from snodo.predicates.registry import PredicateRegistry
from snodo.predicates.scope import FilesInScope
from snodo.predicates.tests import TestsExistForModified

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_constraint(cid, predicate="", severity=Severity.BLOCKER, params=None):
    return Constraint(
        constraint_id=cid,
        description=f"Test constraint {cid}",
        predicate=predicate,
        severity=severity,
        params=params or {},
    )


def _make_state(mode="default"):
    task = Task(id="t1", spec="do something")
    state = LoopState(task=task, current_mode=mode)
    return state


def _make_engine(global_constraints=None, mode_constraints=None):
    """Build a ConstraintEngine with a minimal Protocol stub."""
    protocol = MagicMock(spec=Protocol)
    protocol.global_constraints = global_constraints or []

    if mode_constraints is not None:
        mode_obj = MagicMock()
        mode_obj.constraints = mode_constraints
        protocol.get_mode.return_value = mode_obj
    else:
        protocol.get_mode.return_value = None

    registry = MagicMock()
    engine = ConstraintEngine(
        protocol=protocol,
        predicate_registry=registry,
        workspace_mcp=None,
        git_mcp=None,
    )
    return engine, registry


def _audit_stub():
    calls = []

    def fn(event_type, data):
        calls.append((event_type, data))

    fn.calls = calls
    return fn


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_no_constraints_early_return():
    """No global or mode constraints → early return, constraints_passed True."""
    engine, _ = _make_engine(global_constraints=[], mode_constraints=[])
    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    assert result.constraints_passed is True
    assert result.constraint_violations == []
    assert not audit.calls


def test_global_and_mode_constraints_collected():
    """Global + mode constraints are both included in the evaluation pass."""
    g_constraint = _make_constraint("g1", predicate="always_pass")
    m_constraint = _make_constraint("m1", predicate="always_pass")

    engine, registry = _make_engine(
        global_constraints=[g_constraint],
        mode_constraints=[m_constraint],
    )

    # predicate that passes
    pred = MagicMock()
    pred.evaluate.return_value = MagicMock(passed=True, justification="ok", evidence={})
    registry.lookup.return_value = pred

    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    # lookup called for both constraints
    assert registry.lookup.call_count == 2
    assert result.constraints_passed is True
    assert result.constraint_violations == []


def test_empty_predicate_skipped():
    """Constraint with empty predicate string is skipped (no lookup, no audit)."""
    c = _make_constraint("c1", predicate="")
    engine, registry = _make_engine(global_constraints=[c])

    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    registry.lookup.assert_not_called()
    assert result.constraints_passed is True
    assert result.constraint_violations == []
    assert not audit.calls


def test_unknown_predicate_emits_audit_and_blocks():
    """KeyError from registry.lookup → audit 'constraint_predicate_unknown' + blocker applied."""
    c = _make_constraint("c_unknown", predicate="no_such_pred")
    engine, registry = _make_engine(global_constraints=[c])
    registry.lookup.side_effect = KeyError("no_such_pred")

    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    assert len(audit.calls) == 1
    event_type, data = audit.calls[0]
    assert event_type == "constraint_predicate_unknown"
    assert data["constraint_id"] == "c_unknown"
    assert data["predicate_name"] == "no_such_pred"
    assert data["phase"] == "governance"

    assert result.is_blocked is True
    assert result.halt_type == "constraint"
    assert result.constraints_passed is False
    assert any("c_unknown" in v for v in result.constraint_violations)


def test_predicate_evaluate_exception_treated_as_failure():
    """Exception raised by pred.evaluate → result.passed False, justification contains error text."""
    c = _make_constraint("c_err", predicate="exploding_pred")
    engine, registry = _make_engine(global_constraints=[c])

    pred = MagicMock()
    pred.evaluate.side_effect = RuntimeError("boom")
    registry.lookup.return_value = pred

    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    # Failure applied — blocker by default
    assert result.is_blocked is True
    assert result.constraints_passed is False
    assert any("c_err" in v for v in result.constraint_violations)

    # audit emitted for the violation
    assert len(audit.calls) == 1
    event_type, data = audit.calls[0]
    assert event_type == "constraint_violation"
    assert "Predicate evaluation error" in data["justification"]


def test_predicate_passes_no_violation():
    """Passing predicate → no violation, constraints_passed stays True, no audit."""
    c = _make_constraint("c_pass", predicate="passing_pred")
    engine, registry = _make_engine(global_constraints=[c])

    pred = MagicMock()
    pred.evaluate.return_value = MagicMock(
        passed=True, justification="all good", evidence={}
    )
    registry.lookup.return_value = pred

    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    assert result.constraints_passed is True
    assert result.constraint_violations == []
    assert not audit.calls


def test_predicate_fails_blocker_blocks_state():
    """Failing predicate with severity blocker → is_blocked True, halt_type constraint."""
    c = _make_constraint(
        "c_block", predicate="blocking_pred", severity=Severity.BLOCKER
    )
    engine, registry = _make_engine(global_constraints=[c])

    pred = MagicMock()
    pred.evaluate.return_value = MagicMock(
        passed=False,
        justification="violation found",
        evidence={"detail": "bad"},
    )
    registry.lookup.return_value = pred

    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    assert result.is_blocked is True
    assert result.halt_type == "constraint"
    assert result.constraints_passed is False
    assert any("c_block" in v for v in result.constraint_violations)

    assert len(audit.calls) == 1
    event_type, data = audit.calls[0]
    assert event_type == "constraint_violation"
    assert data["severity"] == "blocker"
    assert data["constraint_id"] == "c_block"
    assert data["evidence"] == {"detail": "bad"}


def test_predicate_fails_warn_no_block():
    """Failing predicate with severity warn → violation appended but is_blocked stays False."""
    c = _make_constraint("c_warn", predicate="warn_pred", severity=Severity.WARN)
    engine, registry = _make_engine(global_constraints=[c])

    pred = MagicMock()
    pred.evaluate.return_value = MagicMock(
        passed=False,
        justification="just a warning",
        evidence={},
    )
    registry.lookup.return_value = pred

    state = _make_state()
    audit = _audit_stub()

    result = engine.evaluate(state, "governance", audit)

    assert result.is_blocked is False
    assert result.halt_type is None
    assert result.constraints_passed is True  # only blocker sets this False
    assert any("c_warn" in v for v in result.constraint_violations)

    assert len(audit.calls) == 1
    event_type, data = audit.calls[0]
    assert event_type == "constraint_violation"
    assert data["severity"] == "warn"


def test_apply_failure_blocker_sets_all_fields():
    """Direct unit test of _apply_failure with blocker severity."""
    state = _make_state()
    state.constraints_passed = True
    state.constraint_violations = []

    c = _make_constraint("c1", predicate="p")
    ConstraintEngine._apply_failure(state, c, "blocker", "reason A")

    assert state.is_blocked is True
    assert state.halt_type == "constraint"
    assert state.constraints_passed is False
    assert "c1: reason A" in state.constraint_violations


def test_apply_failure_non_blocker_no_block():
    """Direct unit test of _apply_failure with non-blocker severity."""
    state = _make_state()
    state.constraints_passed = True
    state.constraint_violations = []

    c = _make_constraint("c2", predicate="p")
    ConstraintEngine._apply_failure(state, c, "warn", "minor issue")

    assert state.is_blocked is False
    assert state.halt_type is None
    assert state.constraints_passed is True
    assert "c2: minor issue" in state.constraint_violations


def _real_scope_engine(workspace):
    constraints = [
        _make_constraint(
            "files_in_scope",
            predicate="files_in_scope",
            params={"scope_paths": ["src/**", "tests/**"]},
        ),
        _make_constraint(
            "tests_exist",
            predicate="tests_exist_for_modified",
            params={
                "test_dir_pattern": "tests/",
                "test_name_pattern": "test_{stem}.py",
            },
        ),
    ]
    protocol = MagicMock(spec=Protocol)
    protocol.global_constraints = constraints
    protocol.get_mode.return_value = None
    registry = PredicateRegistry()
    registry.register("files_in_scope", FilesInScope())
    registry.register("tests_exist_for_modified", TestsExistForModified())
    return ConstraintEngine(protocol, registry, workspace, None)


class _FilesystemWorkspace:
    def __init__(self, root):
        self.root = root

    def file_exists(self, path):
        return (self.root / path).is_file()


def test_2plus_n_constraints_ignore_marker_and_check_real_paths(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src/main.py").write_text("# implementation\n")
    (tmp_path / "tests/test_main.py").write_text("# test\n")
    state = _make_state()
    state.artifacts = ["src/main.py", "tests/test_main.py", "git_commit"]
    artifacts_before = list(state.artifacts)

    result = _real_scope_engine(_FilesystemWorkspace(tmp_path)).evaluate(
        state, "post_validate", _audit_stub()
    )

    assert result.constraint_violations == []
    assert result.constraints_passed is True
    assert result.artifacts == artifacts_before


def test_2plus_n_constraints_report_real_out_of_scope_file_only(tmp_path):
    for directory in ("src", "tests", "docs"):
        (tmp_path / directory).mkdir()
    for path in (
        "src/main.py",
        "tests/test_main.py",
        "tests/test_notes.py",
        "docs/notes.md",
    ):
        (tmp_path / path).write_text("# fixture\n")
    state = _make_state()
    state.artifacts = [
        "src/main.py",
        "tests/test_main.py",
        "docs/notes.md",
        "git_commit",
    ]

    result = _real_scope_engine(_FilesystemWorkspace(tmp_path)).evaluate(
        state, "post_validate", _audit_stub()
    )

    assert len(result.constraint_violations) == 1
    assert "docs/notes.md" in result.constraint_violations[0]
    assert "src/main.py" not in result.constraint_violations[0]
    assert "tests/test_main.py" not in result.constraint_violations[0]
