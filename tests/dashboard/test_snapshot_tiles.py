"""Tests for plain dashboard header and metric snapshot builders."""

from snodo.dashboard.liveness import PhaseMarker, RunRow
from snodo.dashboard.snapshot_tiles import header_state, metric_tiles


def _run(now, started_at=None, markers=None):
    return RunRow(
        kind="task", run_id="task", description="", status="running", pid=None,
        started_at=started_at if started_at is not None else now - 60,
        markers=markers or [PhaseMarker(ts=now - 30, source="audit", label="dispatch")],
    )


def test_header_idle_and_running_states():
    assert header_state({"runs_all": []})["label"] == "Idle"
    now = 1_800_000_000.0
    assert header_state({"now": now, "runs_all": [_run(now)]}) == {
        "label": "Running", "detail": "1 task(s) in flight"
    }


def test_header_waiting_state_takes_precedence_and_counts_only_needs_you():
    now = 1_800_000_000.0
    state = header_state({
        "now": now, "runs_all": [_run(now)],
        "attention": {"awaiting": [
            {"task_ref": "a", "label": "Needs you"},
            {"task_ref": "b", "label": "Needs you"},
            {"task_ref": "c", "label": "Stopped, being sorted out"},
        ]},
    })
    assert state["label"] == "Waiting on you"
    assert "2 task(s)" in state["detail"]


def test_header_running_when_stops_do_not_need_a_person():
    now = 1_800_000_000.0
    state = header_state({
        "now": now, "runs_all": [_run(now)],
        "attention": {"awaiting": [
            {"task_ref": "a", "label": "Stopped, being sorted out"},
        ]},
    })
    assert state == {"label": "Running", "detail": "1 task(s) in flight"}


def test_header_names_not_picked_up_stops_when_nothing_runs():
    now = 1_800_000_000.0
    state = header_state({
        "now": now, "runs_all": [],
        "attention": {"awaiting": [
            {"task_ref": "a", "label": "Stopped, not picked up"},
            {"task_ref": "b", "label": "Stopped, not picked up"},
            {"task_ref": "c", "label": "Stopped, being sorted out"},
        ]},
    })
    assert state["label"] == "Stopped, not picked up"
    assert "2 task(s)" in state["detail"]
    assert "not picked up" in state["detail"]


def test_header_idle_when_only_being_sorted_out_and_nothing_runs():
    now = 1_800_000_000.0
    state = header_state({
        "now": now, "runs_all": [],
        "attention": {"awaiting": [
            {"task_ref": "a", "label": "Stopped, being sorted out"},
        ]},
    })
    assert state == {"label": "Idle", "detail": "No tasks are running"}


def test_tiles_use_supplied_metrics_and_serialize_to_plain_values():
    result = metric_tiles(
        {"now": 1_800_000_000.0, "runs_all": [_run(1_800_000_000.0)]},
        [{"waves": [{"tasks": ["a"]}], "tasks": {"a": "in_progress"}}],
        {"landed": 4, "hourly": [{"hour": "12:00", "landed": 4}],
         "first_try_landed": 3, "first_try_total": 4, "cost": 2.5,
         "runs_without_cost": 1},
    )
    assert result["in_flight"]["value"] == 1
    assert "wave 1/1" in result["in_flight"]["note"]
    assert result["landed"]["value"] == 4
    assert len(result["hourly"]) == 24
    assert result["first_try"]["value"] == 75
    assert result["cost"]["value"] == 2.5
    assert result["runs_without_cost"] == 1


def test_partial_snapshot_does_not_guess_time_window_values():
    result = metric_tiles({"runs": []}, [])
    assert result["landed"]["value"] is None
    assert result["landed"]["note"]
    assert result["first_try"]["value"] is None
    assert result["cost"]["value"] is None
    assert len(result["hourly"]) == 24
    assert all(point["landed"] is None for point in result["hourly"])


def test_stale_running_tasks_do_not_count_and_header_matches_tile():
    now = 1_800_000_000.0
    recent = _run(now)
    stale = _run(
        now,
        started_at=now - 3 * 7 * 24 * 60 * 60,
        markers=[PhaseMarker(ts=now - 3 * 7 * 24 * 60 * 60, source="audit", label="dispatch")],
    )
    snapshot = {"now": now, "runs_all": [recent, stale]}

    assert header_state(snapshot)["detail"] == "1 task(s) in flight"
    assert metric_tiles(snapshot, [])["in_flight"] == {
        "value": 1, "note": "1 running · 0 plans"
    }


def test_empty_snapshot_has_zero_in_flight():
    snapshot = {"now": 1_800_000_000.0, "runs_all": []}
    assert header_state(snapshot) == {"label": "Idle", "detail": "No tasks are running"}
    assert metric_tiles(snapshot, [])["in_flight"]["value"] == 0
