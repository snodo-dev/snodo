from __future__ import annotations

from pathlib import Path

from snodo.infrastructure.tracker_mapping import TrackerMappingStore
from snodo.trackers.base import TrackerError
from snodo.trackers.memory import InMemoryTracker
from snodo.trackers.reconciler import reconcile_plan


def _plan(status: str = "pending") -> dict:
    return {
        "name": "release",
        "intent": "Ship the release",
        "waves": [
            {"id": "one", "tasks": [
                {"id": "T-1", "title": "Build", "status": status},
                {"id": "T-2", "title": "Test", "status": "pending"},
            ]},
            {"id": "two", "tasks": [{"id": "T-3", "title": "Deploy", "status": "completed"}]},
        ],
    }


def _setup(tmp_path: Path):
    tracker = InMemoryTracker(tmp_path, {"tracker_identity": "repo"})
    store = TrackerMappingStore(tmp_path)
    return tracker, store


def test_creates_plan_waves_and_tasks_then_is_idempotent(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    result = reconcile_plan(_plan(), tracker, store)
    assert (result.created, result.failed) == (6, 0)
    refs = list(tracker.items)
    assert len(refs) == 6
    plan_ref = next(ref for ref in refs if ref.kind == "plan")
    wave_one = next(ref for ref in refs if ref.kind == "wave" and ref.id.endswith(":one"))
    wave_two = next(ref for ref in refs if ref.kind == "wave" and ref.id.endswith(":two"))
    assert tracker.items[wave_one]
    parents = {call[1]: call[3] for call in tracker.calls if call[0] == "ensure_item"}
    assert parents[wave_one] == plan_ref
    assert parents[wave_two] == plan_ref
    assert parents[next(ref for ref in refs if ref.kind == "task" and ref.id.endswith(":T-1"))] == wave_one
    assert parents[next(ref for ref in refs if ref.kind == "task" and ref.id.endswith(":T-2"))] == wave_one
    assert parents[next(ref for ref in refs if ref.kind == "task" and ref.id.endswith(":T-3"))] == wave_two
    ensures = sum(call[0] == "ensure_item" for call in tracker.calls)
    statuses = sum(call[0] == "set_status" for call in tracker.calls)

    second = reconcile_plan(_plan(), tracker, store)
    assert second.unchanged == 6
    assert sum(call[0] == "ensure_item" for call in tracker.calls) == ensures
    assert sum(call[0] == "set_status" for call in tracker.calls) == statuses


def test_status_change_updates_only_that_task(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    reconcile_plan(_plan(), tracker, store)
    tracker.calls.clear()
    result = reconcile_plan(_plan("in_progress"), tracker, store)
    assert result.updated == 1
    assert [call[0] for call in tracker.calls].count("set_status") == 1


def test_missing_mapping_finds_existing_items_without_duplicates(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    reconcile_plan(_plan(), tracker, store)
    (tmp_path / ".snodo" / "trackers.json").unlink()
    tracker.calls.clear()
    result = reconcile_plan(_plan(), tracker, store)
    assert result.created == 0
    assert len(tracker.items) == 6
    assert not any(call[0] == "ensure_item" for call in tracker.calls)


def test_failure_isolated_and_plain_exception_recorded(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    original = tracker.ensure_item

    def ensure(reference, title, parent, status):
        if reference.kind == "task" and reference.id.endswith("T-1"):
            raise RuntimeError("unexpected plugin failure")
        return original(reference, title, parent, status)

    tracker.ensure_item = ensure
    result = reconcile_plan(_plan(), tracker, store)
    assert result.failed == 1
    assert result.failures[0]["error"] == "unexpected plugin failure"
    assert any(ref.id.endswith("T-2") for ref in tracker.items)


def test_tracker_error_is_recorded(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    original = tracker.ensure_item

    def ensure(reference, title, parent, status):
        if reference.kind == "task" and reference.id.endswith("T-1"):
            raise TrackerError("remote refused")
        return original(reference, title, parent, status)

    tracker.ensure_item = ensure
    result = reconcile_plan(_plan(), tracker, store)
    assert result.failed == 1
    assert "remote refused" in result.failures[0]["error"]


def test_dry_run_does_not_write_tracker_or_mapping(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    result = reconcile_plan(_plan(), tracker, store, dry_run=True)
    assert result.created == 6
    assert not any(call[0] in {"ensure_item", "set_status"} for call in tracker.calls)
    assert not (tmp_path / ".snodo" / "trackers.json").exists()
