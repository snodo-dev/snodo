"""Tests for validator progress log parsing."""

from snodo.infrastructure.validator_progress import parse_validator_progress


def test_parses_selected_started_and_finished_lines():
    log_tail = (
        "    lint: model selected gpt-4 "
        "(decided_by=score, p=0.91, runner_up=claude (p=0.80))\n"
        "    lint: started (model gpt-4)\n"
        "    lint: finished\n"
    )
    assert parse_validator_progress(log_tail) == [{
        "validator_id": "lint", "model": "gpt-4", "decided_by": "score",
        "probability": 0.91, "runner_up": "claude", "state": "done",
    }]


def test_empty_tail_returns_no_rows():
    assert parse_validator_progress("") == []
