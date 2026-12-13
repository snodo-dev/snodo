from pathlib import Path
from typing import Any, Mapping

import pytest

from snodo.trackers import Tracker, TrackerItem, TrackerReference
from snodo.trackers.conformance import run_tracker_contract
from snodo.trackers.memory import InMemoryTracker


def _factory(root: Path, config: Mapping[str, Any]) -> Tracker:
    return InMemoryTracker(root, config)


def test_tracker_defaults_to_sync_operation() -> None:
    assert InMemoryTracker.operations == frozenset({"sync"})


def test_in_memory_tracker_conforms() -> None:
    run_tracker_contract(_factory)
    tracker = _factory(Path("."), {})
    ref = TrackerReference("task", "one")
    tracker.ensure_item(ref, "One", None, "pending")
    tracker.ensure_item(ref, "One", None, "pending")
    assert len([call for call in tracker.calls if call[0] == "ensure_item"]) == 2
    assert len(tracker.items) == 1


class _LegacyTracker(Tracker):
    def __init__(self, root, config):
        super().__init__(root, config)
        self.backend = InMemoryTracker(root, config)

    def ensure_item(self, reference, title, parent, status):
        return self.backend.ensure_item(reference, title, parent, status)

    def find_item(self, reference):
        return self.backend.find_item(reference)

    def set_status(self, item, status):
        self.backend.set_status(item, status)


def test_tracker_without_content_support_conforms() -> None:
    run_tracker_contract(_LegacyTracker)


class _AlwaysUpdatingTracker(InMemoryTracker):
    def update_item(self, item, reference, title, description, *, dry_run=False):
        return True


def test_contract_catches_non_idempotent_content_updates() -> None:
    with pytest.raises(AssertionError, match="update_item must be idempotent"):
        run_tracker_contract(_AlwaysUpdatingTracker)


class _DuplicateTracker(InMemoryTracker):
    def ensure_item(self, reference, title, parent, status):
        self.calls.append(("ensure_item", reference, title, parent, status))
        key = f"duplicate-{len(self.items)}"
        item = TrackerItem(key, f"memory://items/{key}")
        self.items[reference] = item
        return item


def _duplicate_factory(root: Path, config: Mapping[str, Any]) -> Tracker:
    return _DuplicateTracker(root, config)


def test_contract_catches_duplicate_creation() -> None:
    with pytest.raises(AssertionError, match="idempotent"):
        run_tracker_contract(_duplicate_factory)


class _LeakingTracker(InMemoryTracker):
    def set_status(self, item, status):
        if item.key == "fake":
            raise RuntimeError("service detail")
        super().set_status(item, status)


def _leaking_factory(root: Path, config: Mapping[str, Any]) -> Tracker:
    return _LeakingTracker(root, config)


def test_contract_catches_raw_exception_leak() -> None:
    def failure_probe(tracker: Tracker) -> None:
        tracker.set_status(TrackerItem("fake", "memory://fake"), "pending")

    with pytest.raises(AssertionError, match="leaked RuntimeError"):
        run_tracker_contract(_leaking_factory, failure_probe=failure_probe)


class _UnknownOperationTracker(InMemoryTracker):
    operations = frozenset({"sync", "archive"})


def _unknown_operation_factory(root: Path, config: Mapping[str, Any]) -> Tracker:
    return _UnknownOperationTracker(root, config)


def test_contract_rejects_undeclared_integration_operation() -> None:
    with pytest.raises(AssertionError, match="archive"):
        run_tracker_contract(_unknown_operation_factory)
