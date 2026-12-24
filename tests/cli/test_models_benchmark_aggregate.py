"""Tests for aggregating concurrent benchmark sessions."""

import copy

from snodo.cli.commands.models_benchmark_aggregate import aggregate_sessions


def _result(**overrides):
    base = {
        "time_to_first_token": 1.0,
        "decode_tok_per_sec": 30.0,
        "overall_tok_per_sec": 20.0,
        "output_tokens": 100,
        "prompt_tokens": 10,
        "wall_seconds": 5.0,
    }
    base.update(overrides)
    return base


def test_empty_results_returns_none():
    assert aggregate_sessions([], 3) is None


def test_means_ignore_missing_values():
    first = _result(time_to_first_token=1.0, decode_tok_per_sec=None, overall_tok_per_sec=20.0)
    second = _result(time_to_first_token=3.0, decode_tok_per_sec=40.0, overall_tok_per_sec=None)

    agg = aggregate_sessions([first, second], 2)

    assert agg["time_to_first_token"] == 2.0
    assert agg["decode_tok_per_sec"] == 40.0
    assert agg["overall_tok_per_sec"] == 20.0


def test_means_are_none_when_no_session_has_a_value():
    first = _result(time_to_first_token=None, decode_tok_per_sec=None, overall_tok_per_sec=None)
    second = _result(time_to_first_token=None, decode_tok_per_sec=None, overall_tok_per_sec=None)

    agg = aggregate_sessions([first, second], 2)

    assert agg["time_to_first_token"] is None
    assert agg["decode_tok_per_sec"] is None
    assert agg["overall_tok_per_sec"] is None


def test_total_throughput_uses_longest_wall_time():
    first = _result(output_tokens=100, wall_seconds=5.0)
    second = _result(output_tokens=150, wall_seconds=10.0)

    agg = aggregate_sessions([first, second], 2)

    assert agg["total_tok_per_sec"] == 25.0


def test_total_throughput_is_none_when_wall_time_missing_or_zero():
    no_wall = _result(wall_seconds=None)
    zero_wall = _result(wall_seconds=0)

    assert aggregate_sessions([no_wall], 1)["total_tok_per_sec"] is None
    assert aggregate_sessions([zero_wall], 1)["total_tok_per_sec"] is None


def test_partial_success_reports_sessions_ok_below_sessions():
    agg = aggregate_sessions([_result()], 3)

    assert agg["sessions"] == 3
    assert agg["sessions_ok"] == 1


def test_single_result_equals_input_plus_aggregate_fields():
    result = _result()

    agg = aggregate_sessions([result], 1)

    assert agg == {
        **result,
        "sessions": 1,
        "sessions_ok": 1,
        "total_tok_per_sec": 20.0,
    }


def test_input_dicts_are_not_mutated():
    first = _result(time_to_first_token=1.0)
    second = _result(time_to_first_token=3.0, decode_tok_per_sec=None)
    snapshot = copy.deepcopy([first, second])

    aggregate_sessions([first, second], 2)

    assert [first, second] == snapshot


def test_other_fields_come_from_first_session():
    first = _result(counts_basis="provider-reported usage", prompt_tokens=11)
    second = _result(counts_basis="other", prompt_tokens=99)

    agg = aggregate_sessions([first, second], 2)

    assert agg["counts_basis"] == "provider-reported usage"
    assert agg["prompt_tokens"] == 11
    assert agg["output_tokens"] == 100
    assert agg["wall_seconds"] == 5.0
