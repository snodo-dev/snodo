"""Tests for the three words a stopped task shows on a dashboard.

FILE: tests/dashboard/test_stop_words.py
"""

import pytest

from snodo.dashboard.stop_words import (
    BEING_SORTED_OUT,
    NEEDS_YOU,
    NOT_PICKED_UP,
    stop_label,
)

TWO_MINUTES = 2 * 60
FIFTY_NINE_MINUTES = 59 * 60
SIXTY_MINUTES = 60 * 60

# Each halt type and awaiting audit event the rule names.
NEEDS_YOU_OUTCOMES = [
    "escalate",
    "disagreement_escalated",
    "merge_conflict",
    "merge_conflict_escalated",
    "merge_failed",
    "merge_failed_escalated",
    "unverified_merge_blocked",
]

OTHER_HALT_TYPES = [
    "blocker",
    "validator_error",
    "internal_error",
    "environment_error",
]


@pytest.mark.parametrize("outcome", NEEDS_YOU_OUTCOMES)
@pytest.mark.parametrize("seconds", [0, TWO_MINUTES, FIFTY_NINE_MINUTES, SIXTY_MINUTES])
def test_needs_you_outcomes_always_need_a_person(outcome, seconds):
    assert stop_label(outcome, seconds) == NEEDS_YOU


@pytest.mark.parametrize("outcome", OTHER_HALT_TYPES)
def test_other_halt_types_wait_for_another_run_for_an_hour(outcome):
    assert stop_label(outcome, FIFTY_NINE_MINUTES) == BEING_SORTED_OUT
    assert stop_label(outcome, SIXTY_MINUTES) == NOT_PICKED_UP


def test_unknown_outcome_is_sorted_out_then_not_picked_up():
    assert stop_label("something_new", FIFTY_NINE_MINUTES) == BEING_SORTED_OUT
    assert stop_label("something_new", SIXTY_MINUTES) == NOT_PICKED_UP


def test_missing_outcome_is_sorted_out_then_not_picked_up():
    assert stop_label(None, FIFTY_NINE_MINUTES) == BEING_SORTED_OUT
    assert stop_label(None, SIXTY_MINUTES) == NOT_PICKED_UP


@pytest.mark.parametrize("outcome", ["blocker", "validator_error", "unknown", None])
def test_missing_time_is_being_sorted_out(outcome):
    assert stop_label(outcome, None) == BEING_SORTED_OUT


def test_needs_you_does_not_need_a_time():
    assert stop_label("escalate", None) == NEEDS_YOU
