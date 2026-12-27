from dataclasses import replace

from snodo.run_statistics import TaskOutcome, apply_hand_record


def _outcome(**overrides):
    base = TaskOutcome(
        task_id="task-1",
        outcome="blocker",
        halt_type="validator_error",
        attempts=2,
        duration_seconds=12.5,
        tokens=345,
        cost_usd=0.42,
        cost_source="provider_reported",
        delivered=False,
        first_pass=False,
    )
    return replace(base, **overrides) if overrides else base


def test_hand_completed_entry_reports_completed_and_delivered():
    outcome = _outcome()
    result = apply_hand_record(
        outcome,
        {
            "status": "completed",
            "completed_by": "operator",
            "completed_at": "2026-01-02T00:00:00+00:00",
            "judged": False,
        },
    )
    assert result.outcome == "completed"
    assert result.delivered is True
    assert result.task_id == outcome.task_id
    assert result.halt_type == outcome.halt_type
    assert result.attempts == outcome.attempts
    assert result.duration_seconds == outcome.duration_seconds
    assert result.tokens == outcome.tokens
    assert result.cost_usd == outcome.cost_usd
    assert result.cost_source == outcome.cost_source
    assert result.first_pass == outcome.first_pass


def test_engine_completion_without_judged_leaves_outcome_unchanged():
    outcome = _outcome(outcome="resolved", delivered=True)
    assert apply_hand_record(outcome, {"status": "completed"}) is outcome


def test_judged_true_leaves_outcome_unchanged():
    outcome = _outcome()
    assert apply_hand_record(outcome, {"status": "completed", "judged": True}) is outcome


def test_blocked_entry_leaves_outcome_unchanged():
    outcome = _outcome()
    assert apply_hand_record(outcome, {"status": "blocked", "judged": False}) is outcome


def test_none_and_plain_string_entry_leave_outcome_unchanged():
    outcome = _outcome()
    assert apply_hand_record(outcome, None) is outcome
    assert apply_hand_record(outcome, "completed") is outcome
