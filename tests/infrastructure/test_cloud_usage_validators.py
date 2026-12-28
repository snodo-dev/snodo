"""Tests for projecting validator usage from job records."""

import json

import pytest

from snodo.infrastructure.cloud_usage import UsageRecord, validator_usage_records


def _write_job(tmp_path, job_id, state):
    job_dir = tmp_path / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return job_dir


def _call(validator_id, task_id, model, timestamp, **extra):
    record = {
        "role": f"validator:{validator_id}",
        "task_id": task_id,
        "timestamp": timestamp,
        "model": model,
        "served_model": model,
        "provider": "anthropic",
        "input_tokens": 100,
        "output_tokens": 20,
        "cache_read_tokens": 5,
        "cache_write_tokens": 2,
        "cost": 0.01,
        "cost_source": "provider",
        "duration_ms": 250.0,
        "outcome": "success",
    }
    record.update(extra)
    return record


def test_several_calls_of_one_validator_become_one_summed_row(tmp_path):
    _write_job(tmp_path, "j_one", {
        "usage": [
            _call("lint", "task_1", "claude-sonnet", 100.0),
            _call("lint", "task_1", "claude-sonnet", 101.0, input_tokens=50, output_tokens=10,
                  cache_read_tokens=1, cache_write_tokens=0, cost=0.02, duration_ms=125.5),
        ],
    })

    rows = validator_usage_records(str(tmp_path), "j_one", "task_1", "pre", 50.0)

    assert len(rows) == 1
    row = rows[0]
    assert row["role"] == "validator"
    assert row["validator_id"] == "lint"
    assert row["phase"] == "pre"
    assert row["task_ref"] == "task_1"
    assert row["attempt"] is None
    assert row["model"] == "claude-sonnet"
    assert row["calls"] == 2
    assert row["input_tokens"] == 150
    assert row["output_tokens"] == 30
    assert row["cache_read_tokens"] == 6
    assert row["cache_write_tokens"] == 2
    assert row["duration_ms"] == 375.5
    assert row["cost_usd"] == pytest.approx(0.03)
    assert row["outcome"] == "succeeded"


def test_two_validators_and_two_models_give_one_row_per_pair(tmp_path):
    _write_job(tmp_path, "j_many", {
        "usage": [
            _call("lint", "task_1", "model-a", 100.0),
            _call("tests", "task_1", "model-a", 101.0),
            _call("lint", "task_1", "model-a", 102.0),
            _call("lint", "task_1", "model-b", 103.0, served_model="model-b", cost=0.03),
        ],
    })

    rows = validator_usage_records(str(tmp_path), "j_many", "task_1", "post", 0.0)

    assert [(r["validator_id"], r["model"], r["calls"]) for r in rows] == [
        ("lint", "model-a", 2),
        ("tests", "model-a", 1),
        ("lint", "model-b", 1),
    ]


def test_filters_other_tasks_early_calls_and_other_roles(tmp_path):
    _write_job(tmp_path, "j_filter", {
        "usage": [
            _call("lint", "task_1", "model-a", 99.9),
            _call("lint", "task_2", "model-a", 200.0),
            _call("lint", "task_1", "model-a", 100.0),
            {**_call("lint", "task_1", "model-a", 101.0), "role": "coder"},
            {**_call("lint", "task_1", "model-a", 102.0), "role": "classifier"},
            "not a dict",
            {**_call("lint", "task_1", "model-a", 103.0), "timestamp": "not-a-time"},
            {**_call("lint", "task_1", "model-a", 104.0), "role": "validator:"},
        ],
    })

    rows = validator_usage_records(str(tmp_path), "j_filter", "task_1", "pre", 100.0)

    assert len(rows) == 1
    assert rows[0]["calls"] == 1
    assert rows[0]["input_tokens"] == 100


def test_provider_cost_is_summed_and_estimated_cost_gives_null_cost(tmp_path):
    _write_job(tmp_path, "j_cost", {
        "usage": [
            _call("lint", "task_1", "provider-model", 100.0, cost=0.01, cost_source="provider"),
            _call("lint", "task_1", "provider-model", 101.0, cost=0.02, cost_source="provider"),
            _call("lint", "task_1", "estimate-model", 102.0, cost=99.0, cost_source="estimated"),
            _call("lint", "task_1", "mixed-model", 103.0, cost=0.04, cost_source="provider"),
            _call("lint", "task_1", "mixed-model", 104.0, cost=0.05, cost_source="estimated"),
        ],
    })

    rows = validator_usage_records(str(tmp_path), "j_cost", "task_1", "pre", 0.0)
    by_model = {row["model"]: row for row in rows}

    assert by_model["provider-model"]["cost_usd"] == pytest.approx(0.03)
    assert by_model["estimate-model"]["cost_usd"] is None
    assert by_model["mixed-model"]["cost_usd"] is None


def test_every_row_passes_usage_record_validation(tmp_path):
    _write_job(tmp_path, "j_valid", {
        "usage": [
            _call("lint", "task_1", "model-a", 100.0),
            _call("tests", "task_1", "model-b", 101.0, outcome="failed",
                  error_class="ProviderError"),
        ],
    })

    rows = validator_usage_records(str(tmp_path), "j_valid", "task_1", "post", 0.0)

    assert len(rows) == 2
    for row in rows:
        validated = UsageRecord.model_validate(row)
        assert validated.role == "validator"
        assert validated.phase == "post"


def test_missing_invalid_and_malformed_job_records_give_empty_list(tmp_path):
    assert validator_usage_records(str(tmp_path), "j_missing", "task_1", "pre", 0.0) == []

    job_dir = tmp_path / ".snodo" / "jobs" / "j_bad_json"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text("{not json", encoding="utf-8")
    assert validator_usage_records(str(tmp_path), "j_bad_json", "task_1", "pre", 0.0) == []

    _write_job(tmp_path, "j_bad_usage", {"usage": "not a list"})
    assert validator_usage_records(str(tmp_path), "j_bad_usage", "task_1", "pre", 0.0) == []

    _write_job(tmp_path, "j_bad_state", ["not", "a", "dict"])
    assert validator_usage_records(str(tmp_path), "j_bad_state", "task_1", "pre", 0.0) == []

    for unsafe in ("../escape", "a/b", "..", ".", "", None):
        assert validator_usage_records(str(tmp_path), unsafe, "task_1", "pre", 0.0) == []
