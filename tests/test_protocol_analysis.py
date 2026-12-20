"""Tests for per-cohort validator, halt and first-pass analysis."""

from __future__ import annotations

import json

from snodo.protocol_analysis import analyze_protocol_cohorts


BOUNDARY = "2026-01-10T00:00:00Z"
BACKUP = "protocol.yml.bak-20260110T000000Z"


def _write_audit(root, events):
    snodo = root / ".snodo"
    snodo.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(event) for event in events]
    (snodo / "audit.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_backup(root):
    snodo = root / ".snodo"
    snodo.mkdir(parents=True, exist_ok=True)
    (snodo / BACKUP).write_text("protocol_id: test\n", encoding="utf-8")


def _write_state(root, task_id, state):
    task_dir = root / ".snodo" / "tasks" / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")


def _state(completed_at, *, started_at=None, halt=None, attempts=None):
    state = {
        "task_id": None,
        "started_at": started_at,
        "completed_at": completed_at,
        "status": "completed",
    }
    if halt is not None or attempts is not None:
        payload = dict(halt or {})
        if attempts is not None:
            payload["attempts"] = attempts
        state["halt"] = payload
    return state


def _validate(timestamp, phase, invoked, results):
    return {
        "event_type": "validate",
        "timestamp": timestamp,
        "data": {
            "op": "validate",
            "phase": phase,
            "validators_invoked": invoked,
            "results": results,
        },
    }


def _verdict(validator_id, severity, reused=False):
    return {"validator_id": validator_id, "severity": severity, "reused": reused}


def _project(tmp_path):
    _write_backup(tmp_path)
    _write_audit(tmp_path, [
        _validate(
            "2026-01-05T00:00:00Z", "pre", ["alpha"],
            [_verdict("alpha", "pass"), _verdict("alpha", "blocker")],
        ),
        _validate(
            "2026-01-11T00:00:00Z", "pre", ["alpha"],
            [_verdict("alpha", "blocker"), _verdict("alpha", "pass", reused=True)],
        ),
        _validate(
            "2026-01-12T00:00:00Z", "post", ["beta"],
            [_verdict("beta", "warn")],
        ),
    ])
    _write_state(tmp_path, "before", _state(
        "2026-01-05T12:00:00Z",
        started_at="2026-01-05T11:00:00Z",
        halt={"halt_type": "blocker", "raw_halt_type": "blocked"},
        attempts={"total": 1, "history": [{"attempt": 1, "outcome": "resolved"}]},
    ))
    _write_state(tmp_path, "after-env", {
        "task_id": "after-env",
        "started_at": "2026-01-10T12:00:00Z",
        "completed_at": "2026-01-11T12:00:00Z",
        "status": "blocked",
        "halt": {
            # The raw type names the environment fault even if the canonical
            # field records something else.
            "halt_type": "blocker",
            "raw_halt_type": "execution_error",
            "attempts": {
                "total": 3,
                "history": [{"attempt": 1, "outcome": "blocked"}],
            },
        },
    })
    _write_state(tmp_path, "after-escalation", _state(
        "2026-01-12T12:00:00Z",
        started_at="2026-01-12T10:00:00Z",
        halt={"halt_type": "escalate", "raw_halt_type": "escalated"},
        attempts={"total": 1, "history": [{"attempt": 1, "outcome": "resolved"}]},
    ))
    _write_state(tmp_path, "after-unknown", _state(
        "2026-01-13T12:00:00Z",
        started_at="2026-01-13T10:00:00Z",
    ))
    _write_state(tmp_path, "no-completion", _state(None, started_at="2026-01-09T00:00:00Z"))
    _write_state(tmp_path, "spanning", _state(
        "2026-01-11T00:00:00Z",
        started_at="2026-01-09T23:00:00Z",
    ))
    return analyze_protocol_cohorts(tmp_path)


def test_validator_counts_split_across_two_cohorts(tmp_path):
    result = _project(tmp_path)
    assert len(result["cohorts"]) == 2
    before, after = result["cohorts"]
    assert before["start"] is None
    assert before["end"] == "2026-01-10T00:00:00+00:00"
    assert after["start"] == "2026-01-10T00:00:00+00:00"
    assert after["end"] is None
    assert before["task_count"] == 1
    assert after["task_count"] == 3
    assert before["validators"]["alpha"]["pre"]["severity_counts"] == {
        "pass": 1,
        "blocker": 1,
    }
    assert after["validators"]["alpha"]["pre"]["severity_counts"] == {"blocker": 1}
    assert after["validators"]["beta"]["post"]["severity_counts"] == {"warn": 1}
    assert "beta" not in before["validators"]


def test_reused_verdict_is_kept_out_of_blocker_rate(tmp_path):
    result = _project(tmp_path)
    after = result["cohorts"][1]
    stats = after["validators"]["alpha"]["pre"]
    assert stats["blocker"] == 1
    assert stats["blocker_count"] == 1
    assert stats["blocker_rate"] == 1.0
    assert stats["block_rate"] == 1.0
    assert stats["denominator"] == 1
    assert stats["reused_count"] == 1
    assert stats["reused_severity_counts"] == {"pass": 1}
    assert stats["reused_share"] == 0.5


def test_environment_fault_is_separated_from_code_halt(tmp_path):
    result = _project(tmp_path)
    before, after = result["cohorts"]
    assert before["halt_count"] == 1
    assert before["environment_fault_count"] == 0
    assert before["environment_fault_share"] == 0.0
    assert after["halt_count"] == 2
    assert after["environment_fault_count"] == 1
    assert after["environment_fault_share"] == 0.5
    assert after["environment_faults"] == {
        "numerator": 1,
        "denominator": 2,
        "share": 0.5,
        "rate": 0.5,
    }
    assert after["raw_halt_types"] == {"execution_error": 1, "escalated": 1}
    assert after["halt_types"] == {"blocker": 1, "escalate": 1}


def test_first_pass_recoveries_and_escalations_per_task(tmp_path):
    result = _project(tmp_path)
    before, after = result["cohorts"]
    assert before["first_pass"]["rate"] == 1.0
    assert before["first_pass"]["unknown_count"] == 0
    assert after["first_pass"]["count"] == 1
    assert after["first_pass"]["not_first_pass_count"] == 1
    assert after["first_pass"]["unknown_count"] == 1
    assert after["first_pass"]["denominator"] == 2
    assert after["first_pass"]["rate"] == 0.5
    assert after["recoveries"] == 2
    assert after["recoveries_per_task"] == 2 / 3
    assert after["escalations"] == 1
    assert after["escalations_per_task"] == 1 / 3


def test_unassigned_and_spanning_tasks_are_reported(tmp_path):
    result = _project(tmp_path)
    assert result["unassigned_ids"] == ["no-completion"]
    assert result["unassigned_count"] == 1
    assert result["spanning_ids"] == ["spanning"]
    assert result["spanning_count"] == 1


def test_empty_denominators_are_none_and_result_says_time_based(tmp_path):
    _write_audit(tmp_path, [
        _validate("2026-01-01T00:00:00Z", "pre", ["quiet"], []),
    ])
    result = analyze_protocol_cohorts(tmp_path)
    assert len(result["cohorts"]) == 1
    cohort = result["cohorts"][0]
    assert cohort["task_count"] == 0
    quiet = cohort["validators"]["quiet"]["pre"]
    assert quiet["verdict_count"] == 0
    assert quiet["block_rate"] is None
    assert quiet["rates"] == {"pass": None, "warn": None, "blocker": None}
    assert quiet["reused_share"] is None
    assert cohort["first_pass"]["rate"] is None
    assert cohort["first_pass"]["unknown_count"] == 0
    assert cohort["environment_fault_share"] is None
    assert cohort["environment_faults"]["denominator"] == 0
    assert cohort["recoveries_per_task"] is None
    assert cohort["escalations_per_task"] is None
    assert "time-based" in result["note"]
    assert "not protocol versions" in result["note"]
    assert result["cohorts_are_time_based"] is True
