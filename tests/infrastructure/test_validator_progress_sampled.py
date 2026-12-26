"""Tests for sampled validator selection progress lines."""

from snodo.infrastructure.validator_progress import parse_validator_progress


def test_parses_sampled_selected_line_with_probability():
    log_tail = (
        "    lint: model selected gpt-4 "
        "(decided_by=score, sampled=true, p=0.91)\n"
    )
    assert parse_validator_progress(log_tail) == [{
        "validator_id": "lint", "model": "gpt-4", "decided_by": "score",
        "probability": 0.91, "runner_up": None, "state": "selecting",
    }]


def test_parses_sampled_selected_line_with_runner_up():
    log_tail = (
        "    lint: model selected gpt-4 "
        "(decided_by=score, sampled=true, p=0.91, runner_up=claude (p=0.80))\n"
    )
    assert parse_validator_progress(log_tail) == [{
        "validator_id": "lint", "model": "gpt-4", "decided_by": "score",
        "probability": 0.91, "runner_up": "claude", "state": "selecting",
    }]


def test_parses_unsampled_selected_line_unchanged():
    log_tail = (
        "    lint: model selected gpt-4 "
        "(decided_by=score, p=0.91, runner_up=claude (p=0.80))\n"
    )
    assert parse_validator_progress(log_tail) == [{
        "validator_id": "lint", "model": "gpt-4", "decided_by": "score",
        "probability": 0.91, "runner_up": "claude", "state": "selecting",
    }]
