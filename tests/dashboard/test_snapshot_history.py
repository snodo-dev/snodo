"""Tests for plain dashboard delivery and gate history snapshots."""

import json
from datetime import datetime, timezone

from snodo.dashboard.snapshot_history import delivery_summary, gates_summary


NOW = datetime(2024, 1, 3, 12, tzinfo=timezone.utc)


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_empty_project_with_snodo_has_known_zero_counts(tmp_path):
    (tmp_path / ".snodo").mkdir()
    delivery = delivery_summary(tmp_path, 3, NOW)
    gates = gates_summary(tmp_path, 3, NOW)
    assert delivery["landed"] == 0
    assert delivery["landed_by_day"] == [
        {"date": "2024-01-01", "landed": 0},
        {"date": "2024-01-02", "landed": 0},
        {"date": "2024-01-03", "landed": 0},
    ]
    assert delivery["median_flow_seconds"] is None
    assert delivery["first_try_rate"] is None
    assert gates["sent_back"] == gates["landed_after_retry"] == 0
    assert gates["by_validator"] == gates["records"] == []


def test_landed_task_and_send_back_match_web_metrics(tmp_path):
    root = tmp_path / "project"
    _write(root / ".snodo/plans/p/status.json", {"tasks": {"t1": "completed"}})
    _write(root / ".snodo/tasks/t1/state.json", {
        "started_at": "2024-01-02T10:00:00Z",
        "completed_at": "2024-01-03T11:00:00Z",
        "halt": {"attempts": {"total": 2}},
    })
    _write(root / ".snodo/tasks/t1/attempts/1.json", {
        "plan_name": "p", "completed_at": "2024-01-02T12:00:00Z",
        "halt": {"status": "blocked", "validator_results": [
            {"severity": "blocker", "validator_id": "lint"},
        ]},
    })
    delivery = delivery_summary(root, 3, NOW)
    gates = gates_summary(root, 3, NOW)
    assert delivery["landed"] == 1
    assert delivery["median_flow_seconds"] == 90000
    assert delivery["first_try_rate"] == 0
    assert delivery["landed_by_day"][-1] == {"date": "2024-01-03", "landed": 1}
    assert gates["sent_back"] == gates["landed_after_retry"] == 1
    assert gates["needs_action"] == 0
    assert gates["by_validator"] == [{"validator": "lint", "count": 1}]
    assert gates["records"] == [{
        "time": "2024-01-02T12:00:00+00:00", "task_id": "t1", "plan": "p",
        "stopping_validator": "lint", "outcome": "landed_after_retry",
        "resolution": "landed_after_retry",
    }]


def test_missing_and_unreadable_sources_are_not_zero(tmp_path, monkeypatch):
    assert delivery_summary(tmp_path, 7, NOW)["landed"] is None
    assert gates_summary(tmp_path, 7, NOW)["sent_back"] is None
    (tmp_path / ".snodo").mkdir()
    monkeypatch.setattr("snodo.dashboard.snapshot_history.flow_metrics", lambda *a: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr("snodo.dashboard.snapshot_history.gate_records", lambda *a: (_ for _ in ()).throw(OSError()))
    assert delivery_summary(tmp_path, 7, NOW)["note"]
    assert gates_summary(tmp_path, 7, NOW)["sent_back"] is None
    assert gates_summary(tmp_path, 7, NOW)["note"]


def test_gates_summary_keeps_all_actionable_and_only_twenty_resolved(tmp_path, monkeypatch):
    (tmp_path / ".snodo").mkdir()
    rows = [{
        "task": "old-action", "plan": "p", "validator": "v", "outcome": "not_landed",
        "resolution": "needs_action", "when": "2024-01-01T00:00:00+00:00",
    }]
    rows.extend({
        "task": str(index), "plan": "p", "validator": "v", "outcome": "landed_after_retry",
        "resolution": "landed_after_retry", "when": f"2024-01-02T00:{index:02d}:00+00:00",
    } for index in range(25))
    monkeypatch.setattr("snodo.dashboard.snapshot_history.gate_records", lambda *_args: rows)
    result = gates_summary(tmp_path, 7, NOW)
    assert result["needs_action"] == 1
    assert len(result["records"]) == 21
    assert "old-action" in [record["task_id"] for record in result["records"]]
