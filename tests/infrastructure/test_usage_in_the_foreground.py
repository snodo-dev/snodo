"""A plan run in the foreground keeps its token usage with its tickets."""

from __future__ import annotations

import json
from types import SimpleNamespace

from snodo.infrastructure.cloud_usage import (
    task_usage_records,
    validator_phase_usage,
)
from snodo.infrastructure.tool_telemetry import (
    get_dropped_telemetry_count,
    persist_tool_telemetry,
    reset_dropped_telemetry,
)
from snodo.infrastructure.usage_tracker import UsageTracker


def _write_task_state(root, task_id, usage=None):
    task_dir = root / ".snodo" / "tasks" / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "state.json").write_text(
        json.dumps({"task_id": task_id, "usage": usage or []}), encoding="utf-8"
    )
    return task_dir


def _write_job_state(root, job_id):
    job_dir = root / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "state.json").write_text(
        json.dumps({"job_id": job_id, "usage": []}), encoding="utf-8"
    )
    return job_dir


def _record_call(tracker, *, role, task_id, model="test-model"):
    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=1200, completion_tokens=150)
    )
    tracker.log_success_event(
        {
            "model": model,
            "metadata": {"role": role, "task_id": task_id},
        },
        response,
        1.0,
        1.5,
    )


def _state_usage(task_dir):
    state = json.loads((task_dir / "state.json").read_text(encoding="utf-8"))
    return state.get("usage", [])


def test_foreground_plan_ticket_keeps_coder_and_check_usage_and_event_rows(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    ticket = "1.1_pass"
    task_dir = _write_task_state(tmp_path, ticket)

    tracker = UsageTracker()
    _record_call(tracker, role="coder", task_id=ticket)
    _record_call(tracker, role="validator:checks", task_id=ticket)

    usage = _state_usage(task_dir)
    assert len(usage) == 2
    assert {row["role"] for row in usage} == {"coder", "validator:checks"}
    assert all(
        row["input_tokens"] == 1200 and row["output_tokens"] == 150
        for row in usage
    )

    coder_rows = task_usage_records(str(tmp_path), ticket)
    assert len(coder_rows) == 1
    assert coder_rows[0]["role"] == "coder"
    assert coder_rows[0]["task_ref"] == ticket
    assert coder_rows[0]["input_tokens"] == 1200
    assert coder_rows[0]["output_tokens"] == 150

    check_rows = validator_phase_usage(str(tmp_path), "", ticket, "pre", 0.0)
    assert len(check_rows) == 1
    assert check_rows[0]["role"] == "validator"
    assert check_rows[0]["validator_id"] == "checks"
    assert check_rows[0]["phase"] == "pre"
    assert check_rows[0]["task_ref"] == ticket
    assert check_rows[0]["input_tokens"] == 1200
    assert check_rows[0]["output_tokens"] == 150


def test_repair_round_usage_and_telemetry_go_to_its_ticket(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    ticket = "1.1_repair"
    repair = "1.1_repair_fix_1"
    task_dir = _write_task_state(tmp_path, ticket)

    tracker = UsageTracker()
    _record_call(tracker, role="coder", task_id=repair)
    _record_call(tracker, role="validator:checks", task_id=repair)

    assert len(_state_usage(task_dir)) == 2
    assert not (tmp_path / ".snodo" / "tasks" / repair).exists()

    coder_rows = task_usage_records(str(tmp_path), repair)
    assert len(coder_rows) == 1
    assert coder_rows[0]["task_ref"] == repair
    assert coder_rows[0]["attempt"] == 1
    assert coder_rows[0]["input_tokens"] == 1200

    check_rows = validator_phase_usage(str(tmp_path), "", repair, "post", 0.0)
    assert len(check_rows) == 1
    assert check_rows[0]["task_ref"] == repair
    assert check_rows[0]["input_tokens"] == 1200

    reset_dropped_telemetry()
    persist_tool_telemetry("unknown", {"task_ref": repair, "role": "coder", "turn_index": 1})
    assert get_dropped_telemetry_count() == 0
    state = json.loads((task_dir / "state.json").read_text(encoding="utf-8"))
    assert state["tool_telemetry"] == [
        {"task_ref": repair, "role": "coder", "turn_index": 1}
    ]
    assert not (tmp_path / ".snodo" / "tasks" / repair).exists()


def test_task_prefixed_id_creates_and_keeps_usage_as_before(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)
    task_id = "task_foreground_new"

    tracker = UsageTracker()
    _record_call(tracker, role="coder", task_id=task_id)

    task_dir = tmp_path / ".snodo" / "tasks" / task_id
    assert len(_state_usage(task_dir)) == 1
    rows = task_usage_records(str(tmp_path), task_id)
    assert len(rows) == 1
    assert rows[0]["task_ref"] == task_id
    assert rows[0]["input_tokens"] == 1200


def test_job_with_same_calls_is_counted_once(tmp_path, monkeypatch):
    job_id = "j_foreground_compare"
    ticket = "1.1_pass"
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setenv("SNODO_JOB_ID", job_id)
    job_dir = _write_job_state(tmp_path, job_id)
    task_dir = _write_task_state(tmp_path, ticket)

    tracker = UsageTracker()
    _record_call(tracker, role="coder", task_id=ticket)
    _record_call(tracker, role="validator:checks", task_id=ticket)

    job_usage = _state_usage(job_dir)
    assert len(job_usage) == 2
    assert all(
        row["input_tokens"] == 1200 and row["output_tokens"] == 150
        for row in job_usage
    )
    assert len(_state_usage(task_dir)) == 2

    check_rows = validator_phase_usage(str(tmp_path), job_id, ticket, "pre", 0.0)
    assert len(check_rows) == 1
    assert check_rows[0]["calls"] == 1
    assert check_rows[0]["input_tokens"] == 1200

    coder_rows = task_usage_records(str(tmp_path), ticket)
    assert len(coder_rows) == 1
    assert coder_rows[0]["calls"] == 1
    assert coder_rows[0]["input_tokens"] == 1200


def test_unknown_id_leaves_no_new_task_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("SNODO_JOB_ID", raising=False)

    tracker = UsageTracker()
    _record_call(tracker, role="coder", task_id="1.9_unknown")
    _record_call(tracker, role="validator:checks", task_id="../escape")

    assert not (tmp_path / ".snodo" / "tasks").exists()
