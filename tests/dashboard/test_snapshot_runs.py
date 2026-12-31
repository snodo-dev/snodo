"""Tests for plain dashboard run snapshots."""

from snodo.dashboard.snapshot_runs import build_run_snapshot, parse_validator_progress


NOW = 1_700_000_100.0


def test_running_plan_with_validator_progress_and_queue():
    result = build_run_snapshot(
        {"runs_all": [{"kind": "task", "run_id": "a", "status": "running",
                       "started_at": NOW - 20, "phase": "validate", "description": "Build it"}],
         "tail_events": [{"event_type": "plan_run", "data": {
             "plan_name": "release", "trigger": "queue", "queue": "nightly"}}]},
        [{"name": "release", "waves": [{"tasks": ["a", "b"]}],
          "tasks": {"a": "in_progress", "b": "pending"}}],
        [{"job_id": "job-1", "task_ref": "a", "started_at": NOW - 20}],
        {"job-1": "    lint: model selected gpt-4 (decided_by=score, p=0.91, runner_up=claude (p=0.80))\n"
                   "    lint: started (model gpt-4)\n    lint: finished\n"}, NOW,
    )
    plan = result["in_flight"][0]
    assert plan["queue"] == "nightly"
    assert plan["elapsed_seconds"] == 20
    assert [segment["status"] for segment in plan["segments"]] == ["in_progress", "pending"]
    assert plan["tasks"][0]["phase"] == "validate"
    assert plan["tasks"][0]["validators"] == [{
        "validator_id": "lint", "model": "gpt-4", "decided_by": "score",
        "probability": 0.91, "runner_up": "claude", "state": "done",
    }]


def test_plan_without_validator_lines_has_no_entries():
    result = build_run_snapshot({"runs_all": []}, [{"name": "p", "waves": [], "updated_at": NOW,
                                "tasks": {"t": "queued"}}], [], {}, NOW)
    assert result["in_flight"][0]["tasks"][0]["validators"] == []


def test_truncated_log_keeps_unavailable_fields_none():
    parsed = parse_validator_progress("    qa: started (model local)\n    partial tail")
    assert parsed == [{"validator_id": "qa", "model": "local", "decided_by": None,
                       "probability": None, "runner_up": None, "state": "running"}]


def test_empty_project():
    assert build_run_snapshot({}, [], [], {}, NOW) == {
        "in_flight": [], "waiting": [], "outcomes": []}


def test_waiting_and_recent_outcomes_use_recorded_values():
    result = build_run_snapshot({
        "attention": {"awaiting": [{
            "task_ref": "p:a", "awaits": "authorization", "outcome": "escalate",
            "label": "Needs you", "waited_seconds": 35,
        }]},
        "runs_all": [
            {"kind": "task", "run_id": "old", "status": "failed", "started_at": 10,
             "duration_seconds": 8, "cost_total": 1.5, "completed_at": 18, "validator_id": "guard"},
            {"kind": "task", "run_id": "new", "status": "completed", "started_at": 20,
             "duration_seconds": 4, "cost_total": None, "completed_at": 24},
        ]}, [], [], {}, NOW)
    assert result["waiting"] == [{"task_id": "p:a", "label": "Needs you", "waited_seconds": 35.0}]
    assert [row["task_id"] for row in result["outcomes"]] == ["new", "old"]
    assert result["outcomes"][1]["outcome"] == "failed"
    assert result["outcomes"][1]["validator"] == "guard"
    assert result["outcomes"][1]["cost"] == 1.5


def test_in_flight_includes_recent_activity_and_excludes_old_pending_plans():
    plans = [
        {"name": "recent", "tasks": {"a": "completed"}, "waves": []},
        {"name": "old", "tasks": {"b": "pending"}, "waves": []},
        {"name": "unfinished", "tasks": {"c": "pending"}, "waves": []},
    ]
    runs = [
        {"kind": "task", "run_id": "a", "status": "completed",
         "started_at": NOW - 3600, "completed_at": NOW - 3500},
        {"kind": "task", "run_id": "b", "status": "failed",
         "started_at": NOW - 3 * 86400, "completed_at": NOW - 3 * 86400 + 10},
    ]
    result = build_run_snapshot({"runs_all": runs}, plans, [], {}, NOW)
    assert [plan["name"] for plan in result["in_flight"]] == ["recent"]


def test_running_task_is_included_regardless_of_age():
    result = build_run_snapshot(
        {"runs_all": [{"kind": "task", "run_id": "a", "status": "running",
                       "started_at": NOW - 30 * 86400}]},
        [{"name": "long-running", "tasks": {"a": "in_progress"}, "waves": []}],
        [], {}, NOW,
    )
    assert [plan["name"] for plan in result["in_flight"]] == ["long-running"]


def test_in_flight_orders_by_latest_activity_then_name():
    plans = [
        {"name": "zeta", "tasks": {"z": "completed"}, "waves": []},
        {"name": "beta", "tasks": {"b": "completed"}, "waves": []},
        {"name": "alpha", "tasks": {"a": "completed"}, "waves": []},
    ]
    runs = [
        {"kind": "task", "run_id": "z", "status": "completed", "completed_at": NOW - 100},
        {"kind": "task", "run_id": "b", "status": "completed", "completed_at": NOW - 50},
        {"kind": "task", "run_id": "a", "status": "completed", "completed_at": NOW - 50},
    ]
    result = build_run_snapshot({"runs_all": runs}, plans, [], {}, NOW)
    assert [plan["name"] for plan in result["in_flight"]] == ["alpha", "beta", "zeta"]


def test_waiting_strip_orders_needs_you_then_not_picked_up_then_sorted_out():
    awaiting = [
        {"task_ref": "c", "label": "Stopped, being sorted out", "waited_seconds": 300},
        {"task_ref": "b", "label": "Stopped, not picked up", "waited_seconds": 7200},
        {"task_ref": "a", "label": "Needs you", "waited_seconds": 60},
    ]
    result = build_run_snapshot({"attention": {"awaiting": awaiting}}, [], [], {}, NOW)
    assert [row["task_id"] for row in result["waiting"]] == ["a", "b", "c"]
    assert [row["label"] for row in result["waiting"]] == [
        "Needs you", "Stopped, not picked up", "Stopped, being sorted out",
    ]
    assert [row["waited_seconds"] for row in result["waiting"]] == [60.0, 7200.0, 300.0]
