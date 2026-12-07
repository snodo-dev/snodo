"""Tests for plain dashboard header and metric snapshot builders."""

from snodo.dashboard.snapshot_tiles import header_state, metric_tiles


def test_header_idle_and_running_states():
    assert header_state({"runs_all": []})["label"] == "Idle"
    assert header_state({"runs_all": [{"kind": "task", "status": "running"}]}) == {
        "label": "Running", "detail": "1 task(s) in flight"
    }


def test_header_waiting_state_takes_precedence():
    state = header_state({
        "runs_all": [{"kind": "task", "status": "running"}],
        "attention": {"awaiting": [{"task_ref": "a"}, {"task_ref": "b"}]},
    })
    assert state["label"] == "Waiting on you"
    assert "2 task(s)" in state["detail"]


def test_tiles_use_supplied_metrics_and_serialize_to_plain_values():
    result = metric_tiles(
        {"runs_all": [{"kind": "task", "status": "running"}]},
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
