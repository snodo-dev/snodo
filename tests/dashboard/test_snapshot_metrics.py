"""Tests for bounded last-24-hour tile metrics."""

import json
from datetime import datetime, timezone

from snodo.dashboard.snapshot import build_snapshot
from snodo.dashboard.snapshot_metrics import snapshot_metrics

NOW = datetime(2026, 12, 9, 12, 30, tzinfo=timezone.utc)


def _json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _task(root, task_id, completed, attempts=None):
    state = {"completed_at": completed.isoformat()}
    if attempts is not None:
        state["halt"] = {"attempts": {"total": attempts}}
    path = _json(root / ".snodo" / "tasks" / task_id / "state.json", state)
    return path


def test_metrics_bucket_landed_and_count_first_try(tmp_path, monkeypatch):
    early = NOW.replace(hour=10)
    late = NOW.replace(hour=11)
    p1 = _task(tmp_path, "one", early, attempts=1)
    p2 = _task(tmp_path, "two", late, attempts=2)
    for path in (p1, p2):
        import os
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    monkeypatch.setattr("snodo.dashboard.snapshot_metrics.DashboardDataProvider.get_tasks", lambda *_: [
        {"task_id": "one", "status": "completed"}, {"task_id": "two", "status": "completed"}])
    metrics = snapshot_metrics(tmp_path, NOW)
    assert metrics["landed"] == 2
    assert len(metrics["hourly"]) == 24
    assert metrics["hourly"][21]["landed"] == 1
    assert metrics["hourly"][22]["landed"] == 1
    assert (metrics["first_try_landed"], metrics["first_try_total"]) == (2, 2)


def test_count_runs_without_cost_and_known_empty_window(tmp_path):
    metrics = snapshot_metrics(tmp_path, NOW)
    assert metrics["landed"] == 0
    assert [point["landed"] for point in metrics["hourly"]] == [0] * 24
    assert metrics["runs_without_cost"] == 0


def test_cap_makes_metrics_unknown(tmp_path, monkeypatch):
    import os
    for index in range(501):
        path = _json(tmp_path / ".snodo" / "tasks" / f"task-{index}" / "state.json", {})
        os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    result = snapshot_metrics(tmp_path, NOW)
    assert result["landed"] is None
    assert result["first_try_total"] is None


def test_snapshot_passes_metrics_to_tiles(tmp_path, monkeypatch):
    expected = {"landed": 0, "hourly": [{"hour": "x", "landed": 0}] * 24,
                "first_try_landed": 0, "first_try_total": 0, "cost": 0.0,
                "runs_without_cost": 0}
    monkeypatch.setattr("snodo.dashboard.snapshot.snapshot_metrics.snapshot_metrics", lambda *_: expected)
    snapshot = build_snapshot(tmp_path)
    assert snapshot["tiles"]["landed"]["value"] == 0
    assert snapshot["tiles"]["hourly"] == expected["hourly"]
    assert snapshot["tiles"]["runs_without_cost"] == 0


def test_count_finished_runs_missing_cost(tmp_path):
    import os
    state_path = _json(tmp_path / ".snodo" / "jobs" / "job-1" / "state.json",
                       {"completed_at": NOW.isoformat(), "status": "completed"})
    os.utime(state_path, (NOW.timestamp(), NOW.timestamp()))
    metrics = snapshot_metrics(tmp_path, NOW)
    assert metrics["runs_without_cost"] == 1
    assert metrics["cost"] == 0.0


def test_sent_back_task_without_attempt_total_matches_flow_definition(tmp_path, monkeypatch):
    path = _json(tmp_path / ".snodo" / "tasks" / "returned" / "state.json",
                 {"completed_at": NOW.isoformat(), "halt": {"status": "blocked"}})
    import os
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    monkeypatch.setattr("snodo.dashboard.snapshot_metrics.DashboardDataProvider.get_tasks", lambda *_: [
        {"task_id": "returned", "status": "completed"}])

    metrics = snapshot_metrics(tmp_path, NOW)

    assert (metrics["first_try_landed"], metrics["first_try_total"]) == (0, 1)
