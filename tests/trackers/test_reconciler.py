from __future__ import annotations

from pathlib import Path

import pytest

from snodo.infrastructure.tracker_mapping import TrackerMappingStore
from snodo.trackers.base import TrackerError, TrackerReference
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


def test_creates_items_with_plan_wave_and_task_content(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    plan = {
        "name": "release",
        "intent": "Ship the release\nKeep the service online",
        "waves": [
            {"id": "one", "title": "Build", "description": "Prepare the release", "tasks": [
                {"id": "T-1", "title": "Compile", "description": "Build the package"},
                {"id": "T-2", "title": "T-2", "description": ""},
                {"id": "T-3", "title": ""},
                {"id": "T-4"},
                "T-5",
            ]},
            {"id": "two", "tasks": []},
        ],
    }
    expected = {
        TrackerReference("plan", "release"): ("release", "Ship the release\nKeep the service online"),
        TrackerReference("wave", "release:one"): ("release — Wave 1: Build", "Prepare the release"),
        TrackerReference("task", "release:T-1"): ("Compile", "Build the package"),
        TrackerReference("task", "release:T-2"): ("T-2", None),
        TrackerReference("task", "release:T-3"): ("T-3", None),
        TrackerReference("task", "release:T-4"): ("T-4", None),
        TrackerReference("task", "release:T-5"): ("T-5", None),
        TrackerReference("wave", "release:two"): ("release — Wave 2", None),
    }

    result = reconcile_plan(plan, tracker, store)

    assert (result.created, result.updated, result.unchanged, result.failed) == (8, 0, 0, 0)
    assert tracker.content == expected
    writes = [call for call in tracker.calls if call[0] in {"ensure_item", "update_item"}]
    for ensure, update in zip(writes[::2], writes[1::2], strict=True):
        _, reference, title, _, _ = ensure
        assert update == ("update_item", tracker.items[reference], reference, *expected[reference], False)
        assert title == expected[reference][0]
    assert len(writes) == 2 * len(expected)


@pytest.mark.parametrize("change_status", [False, True])
def test_existing_item_content_change_is_counted_once(tmp_path: Path, change_status: bool):
    tracker, store = _setup(tmp_path)
    reconcile_plan(_plan(), tracker, store)
    plan = _plan("in_progress" if change_status else "pending")
    plan["waves"][0]["tasks"][0].update(title="Compile", description="Build the package")
    tracker.calls.clear()

    result = reconcile_plan(plan, tracker, store)

    assert (result.created, result.updated, result.unchanged, result.failed) == (0, 1, 5, 0)
    assert [call[0] for call in tracker.calls].count("set_status") == int(change_status)
    assert [call[2] for call in tracker.calls if call[0] == "update_item"] == list(tracker.items)
    assert tracker.content[TrackerReference("task", "release:T-1")] == ("Compile", "Build the package")
    assert reconcile_plan(plan, tracker, store).unchanged == 6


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
    assert not any(call[0] in {"ensure_item", "set_status", "update_item"} for call in tracker.calls)
    assert not (tmp_path / ".snodo" / "trackers.json").exists()


def test_dry_run_reports_content_change_without_writing(tmp_path: Path):
    tracker, store = _setup(tmp_path)
    reconcile_plan(_plan(), tracker, store)
    initial_content = tracker.content.copy()
    mapping_path = tmp_path / ".snodo" / "trackers.json"
    initial_mapping = mapping_path.read_bytes()
    plan = _plan("in_progress")
    plan.pop("intent")
    tracker.calls.clear()

    result = reconcile_plan(plan, tracker, store, dry_run=True)

    assert (result.created, result.updated, result.unchanged, result.failed) == (0, 2, 4, 0)
    assert tracker.content == initial_content
    assert mapping_path.read_bytes() == initial_mapping
    assert [call[2] for call in tracker.calls] == list(tracker.items)
    assert all(call[0] == "update_item" and call[-1] is True for call in tracker.calls)

    assert reconcile_plan(plan, tracker, store).updated == 2
    assert tracker.content[TrackerReference("plan", "release")] == ("release", None)
