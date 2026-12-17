"""Tests for demo-local run record extraction."""

import json

import pytest

from demo.record import build_record, find_new_task_id


def _state(tmp_path, task_id, state):
    path = tmp_path / ".snodo" / "tasks" / task_id / "state.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(state))
    return build_record(tmp_path, task_id, "provider/model", "governed")


def test_completed_task_is_passed(tmp_path):
    record = _state(
        tmp_path, "task-1", {"status": "completed", "cost": {"duration": 1.5}}
    )
    assert record["outcome"] == "passed"


def test_blocker_keeps_validator_justification(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {
            "status": "blocked",
            "halt": {
                "halt_type": "blocker",
                "validator_results": [
                    {
                        "validator_id": "v1",
                        "severity": "blocker",
                        "justification": "must fix",
                    }
                ],
            },
        },
    )
    assert record["outcome"] == "blocked"
    assert record["validator_findings"][0]["justification"] == "must fix"


def test_escalate_is_halted(tmp_path):
    record = _state(
        tmp_path, "task-1", {"status": "blocked", "halt": {"halt_type": "escalate"}}
    )
    assert record["outcome"] == "halted"


def test_engine_fault_is_error_with_halt_type(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {"status": "failed", "halt": {"halt_type": "internal_error"}},
    )
    assert (record["outcome"], record["halt_type"]) == ("error", "internal_error")


def test_missing_state_is_unknown(tmp_path):
    record = build_record(tmp_path, "missing", "provider/model", "bare")
    assert record["outcome"] == "unknown"


def test_absent_tokens_and_cost_stay_null(tmp_path):
    record = _state(tmp_path, "task-1", {"status": "completed"})
    assert record["input_tokens"] is None
    assert record["output_tokens"] is None
    assert record["cost_usd"] is None
    assert record["cost_source"] == "unavailable"


def test_new_task_id_found_from_before_and_after_listings():
    assert find_new_task_id(["old"], ["old", "new"]) == "new"
    with pytest.raises(ValueError, match="found 0"):
        find_new_task_id(["old"], ["old"])
    with pytest.raises(ValueError, match="found 2"):
        find_new_task_id([], ["one", "two"])


def test_wall_seconds_reads_nested_cost_duration(tmp_path):
    record = _state(
        tmp_path, "task-1", {"status": "completed", "cost": {"duration_seconds": 125.5}}
    )
    assert record["wall_seconds"] == 125.5


def test_wall_seconds_computes_from_timestamps(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {"status": "completed", "started_at": 1000.0, "completed_at": 1125.5},
    )
    assert record["wall_seconds"] == 125.5


def test_wall_seconds_computes_from_iso_timestamps(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {
            "status": "completed",
            "started_at": "2026-12-16T10:00:00+00:00",
            "completed_at": "2026-12-16T10:02:05.500000+00:00",
        },
    )
    assert record["wall_seconds"] == 125.5


def test_wall_seconds_prefers_recorded_durations_over_timestamps(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {
            "status": "completed",
            "wall_seconds": 10,
            "duration_seconds": 20,
            "cost": {"duration_seconds": 30},
            "started_at": 1000.0,
            "completed_at": 1040.0,
        },
    )
    assert record["wall_seconds"] == 10
    record = _state(
        tmp_path,
        "task-2",
        {
            "status": "completed",
            "duration_seconds": 20,
            "cost": {"duration_seconds": 30},
            "started_at": 1000.0,
            "completed_at": 1040.0,
        },
    )
    assert record["wall_seconds"] == 20
    record = _state(
        tmp_path,
        "task-3",
        {
            "status": "completed",
            "cost": {"duration_seconds": 30},
            "started_at": 1000.0,
            "completed_at": 1040.0,
        },
    )
    assert record["wall_seconds"] == 30


def test_wall_seconds_malformed_timestamp_is_null(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {
            "status": "completed",
            "started_at": "not-a-timestamp",
            "completed_at": "2026-12-16T10:00:00+00:00",
        },
    )
    assert record["wall_seconds"] is None


def test_wall_seconds_unfinished_run_is_null(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {"status": "running", "started_at": 1000.0, "cost": {"duration_seconds": None}},
    )
    assert record["wall_seconds"] is None


def test_halt_reason_is_copied_when_present(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {
            "status": "failed",
            "halt": {
                "halt_type": "environment_error",
                "reason": "turn budget exhausted after 40 turns",
            },
        },
    )
    assert record["halt_reason"] == "turn budget exhausted after 40 turns"


def test_halt_reason_is_null_when_absent(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {"status": "failed", "halt": {"halt_type": "environment_error"}},
    )
    assert record["halt_reason"] is None


def test_halt_reason_is_shortened_to_a_sensible_length(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {
            "status": "failed",
            "halt": {"halt_type": "environment_error", "reason": "x" * 5000},
        },
    )
    assert len(record["halt_reason"]) == 1000


def test_served_models_are_distinct_and_in_order(tmp_path):
    record = _state(
        tmp_path,
        "task-1",
        {
            "status": "completed",
            "usage": [
                {"model": "requested", "served_model": "served-a"},
                {"model": "requested", "served_model": "served-b"},
                {"model": "requested", "served_model": "served-a"},
                {"model": "requested", "served_model": None},
            ],
        },
    )
    assert record["served_models"] == ["served-a", "served-b"]


def test_served_models_are_empty_without_usage(tmp_path):
    record = _state(tmp_path, "task-1", {"status": "completed"})
    assert record["served_models"] == []
