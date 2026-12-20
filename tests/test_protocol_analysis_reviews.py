"""Tests for review outcomes and usage per protocol cohort."""

from __future__ import annotations

import json
from pathlib import Path

from snodo.infrastructure.audit import AuditLog
from snodo.protocol_analysis_reviews import review_and_usage_by_cohort
from snodo.protocol_cohorts import build_protocol_cohorts


def _write_task(root: Path, task_id: str, completed_at: str, usage=None) -> dict:
    state = {
        "task_id": task_id,
        "status": "completed",
        "started_at": completed_at,
        "completed_at": completed_at,
        "usage": usage or [],
    }
    folder = root / ".snodo" / "tasks" / task_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return state


def _audit(root: Path) -> AuditLog:
    (root / ".snodo").mkdir(parents=True, exist_ok=True)
    return AuditLog(str(root / ".snodo" / "audit.log"))


def test_review_outcomes_split_across_two_cohorts_and_unmatched_review_counted(tmp_path):
    states = [
        _write_task(tmp_path, "task_before", "2026-12-17T23:00:00Z"),
        _write_task(tmp_path, "task_amended", "2026-12-17T23:40:00Z"),
        _write_task(tmp_path, "task_discarded", "2026-12-17T23:45:00Z"),
        _write_task(tmp_path, "task_unreviewed", "2026-12-17T23:50:00Z"),
    ]
    audit = _audit(tmp_path)
    audit.append_event("task_merged", {
        "op": "task_merged", "task_ref": "task_before", "merge_sha": "a" * 40,
    })
    audit.append_event("human_review_recorded", {
        "op": "human_review_recorded", "task_ref": "task_before",
        "merge_sha": "a" * 40, "verdict": "accepted",
    })
    audit.append_event("task_merged", {
        "op": "task_merged", "task_ref": "task_amended", "merge_sha": "b" * 40,
    })
    audit.append_event("human_review_recorded", {
        "op": "human_review_recorded", "task_ref": "task_amended",
        "merge_sha": "b" * 40, "verdict": "amended",
    })
    audit.append_event("task_merged", {
        "op": "task_merged", "task_ref": "task_discarded", "merge_sha": "c" * 40,
    })
    audit.append_event("human_review_recorded", {
        "op": "human_review_recorded", "task_ref": "task_discarded",
        "merge_sha": "c" * 40, "verdict": "discarded",
    })
    audit.append_event("task_merged", {
        "op": "task_merged", "task_ref": "task_unreviewed", "merge_sha": "d" * 40,
    })
    audit.append_event("human_review_recorded", {
        "op": "human_review_recorded", "task_ref": "task_missing",
        "merge_sha": "e" * 40, "verdict": "accepted",
    })

    cohorts = build_protocol_cohorts(
        ["protocol.yml.bak-20261217T233000Z"], states
    )
    result = review_and_usage_by_cohort(tmp_path, cohorts)

    assert result["cohort_basis"] == "time-based"
    assert "time-based" in result["cohort_note"]
    assert result["unmatched_review_count"] == 1
    assert result["unmatched_review_ids"] == ["e" * 40]

    before, after = result["windows"]
    assert before["task_ids"] == ["task_before"]
    assert before["review_outcomes"] == {
        "accepted": 1,
        "amended": 0,
        "discarded": 0,
        "unreviewed": 0,
        "reviewed": 1,
        "total": 1,
        "acceptance_rate": 1.0,
    }
    assert after["task_ids"] == ["task_amended", "task_discarded", "task_unreviewed"]
    assert after["review_outcomes"] == {
        "accepted": 0,
        "amended": 1,
        "discarded": 1,
        "unreviewed": 1,
        "reviewed": 2,
        "total": 3,
        "acceptance_rate": 0.0,
    }


def test_usage_call_in_task_and_job_counted_once_and_missing_cost_kept_apart(
    tmp_path,
):
    zero_state = _write_task(
        tmp_path,
        "task_zero_cost",
        "2026-12-17T23:00:00Z",
        usage=[{
            "role": "coder",
            "input_tokens": 100,
            "output_tokens": 50,
            "duration_ms": 1200,
            "cost": 0.0,
        }],
    )
    missing_state = _write_task(
        tmp_path,
        "task_missing_cost",
        "2026-12-17T23:01:00Z",
        usage=[{
            "role": "coder",
            "input_tokens": 20,
            "output_tokens": 10,
            "duration_ms": 300,
        }],
    )
    # The same calls are also persisted on the job. Reading task state only
    # must count each call once.
    job_dir = tmp_path / ".snodo" / "jobs" / "j_1"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(
        json.dumps({
            "usage": [
                {**zero_state["usage"][0], "task_id": "task_zero_cost"},
                {**missing_state["usage"][0], "task_id": "task_missing_cost"},
            ]
        }),
        encoding="utf-8",
    )

    cohorts = build_protocol_cohorts([], [zero_state, missing_state])
    result = review_and_usage_by_cohort(tmp_path, cohorts)
    window = result["windows"][0]
    usage = window["usage"]

    assert usage["totals"]["calls"] == 2
    assert usage["totals"]["input_tokens"] == 120
    assert usage["totals"]["output_tokens"] == 60
    assert usage["totals"]["duration_ms"] == 1500
    assert usage["totals"]["cost"] == 0.0

    assert usage["tasks"]["task_zero_cost"]["cost"] == 0.0
    assert usage["tasks"]["task_missing_cost"]["cost"] is None
    assert usage["tasks"]["task_zero_cost"]["input_tokens"] == 100
    assert usage["tasks"]["task_missing_cost"]["input_tokens"] == 20
    assert usage["missing_counts"] == {
        "input_tokens": 0,
        "output_tokens": 0,
        "duration_ms": 0,
        "cost": 1,
    }
    assert usage["tasks_with_missing_values"] == 1
    assert usage["averages"]["input_tokens"] == 60
    assert usage["averages"]["cost"] == 0.0
    assert window["review_outcomes"]["acceptance_rate"] is None


def test_empty_sets_and_missing_usage_values_are_none_not_zero(tmp_path):
    empty_cohorts = build_protocol_cohorts([], [])
    empty = review_and_usage_by_cohort(tmp_path, empty_cohorts)
    window = empty["windows"][0]
    assert window["task_count"] == 0
    assert window["review_outcomes"] == {
        "accepted": 0,
        "amended": 0,
        "discarded": 0,
        "unreviewed": 0,
        "reviewed": 0,
        "total": 0,
        "acceptance_rate": None,
    }
    assert window["usage"]["tasks"] == {}
    assert window["usage"]["totals"] == {
        "calls": 0,
        "input_tokens": None,
        "output_tokens": None,
        "duration_ms": None,
        "cost": None,
    }
    assert all(value is None for value in window["usage"]["averages"].values())
    assert window["usage"]["missing_counts"] == {
        "input_tokens": 0,
        "output_tokens": 0,
        "duration_ms": 0,
        "cost": 0,
    }
    assert window["usage"]["tasks_with_missing_values"] == 0
    assert empty["unmatched_review_count"] == 0

    state = _write_task(
        tmp_path,
        "task_no_measurements",
        "2026-12-17T23:00:00Z",
        usage=[{"role": "coder"}],
    )
    one_window = review_and_usage_by_cohort(
        tmp_path, build_protocol_cohorts([], [state])
    )["windows"][0]
    task_usage = one_window["usage"]["tasks"]["task_no_measurements"]
    assert task_usage["calls"] == 1
    assert task_usage["input_tokens"] is None
    assert task_usage["output_tokens"] is None
    assert task_usage["duration_ms"] is None
    assert task_usage["cost"] is None
    assert one_window["usage"]["totals"]["input_tokens"] is None
    assert one_window["usage"]["totals"]["cost"] is None
    assert one_window["usage"]["averages"]["cost"] is None
    assert one_window["usage"]["missing_counts"] == {
        "input_tokens": 1,
        "output_tokens": 1,
        "duration_ms": 1,
        "cost": 1,
    }
    assert one_window["usage"]["tasks_with_missing_values"] == 1


def test_windows_without_item_ids_place_tasks_by_completion_bounds(tmp_path):
    _write_task(tmp_path, "task_inside", "2026-12-17T23:00:00Z")
    _write_task(tmp_path, "task_late", "2026-12-18T01:00:00Z")
    result = review_and_usage_by_cohort(
        tmp_path,
        [
            {
                "start": "2026-12-17T22:00:00+00:00",
                "end": "2026-12-18T00:00:00+00:00",
            },
            {
                "start": "2026-12-18T00:00:00+00:00",
                "end": None,
            },
        ],
    )
    assert result["windows"][0]["task_ids"] == ["task_inside"]
    assert result["windows"][1]["task_ids"] == ["task_late"]
