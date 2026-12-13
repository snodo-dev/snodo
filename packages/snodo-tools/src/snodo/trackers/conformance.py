"""Reusable, pytest-independent checks for ``snodo.trackers`` plugins.

Call :func:`run_tracker_contract` from a plugin's own pytest test. For adapters
that can be directed at a fake service, pass a ``failure_probe`` which makes
one operation fail at the service boundary; the suite verifies it raises
``TrackerError`` rather than leaking an implementation exception.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Mapping

from snodo.integrations.contracts import get_category
from snodo.trackers.base import TaskStatus, Tracker, TrackerError, TrackerReference

STATUSES: tuple[TaskStatus, ...] = ("pending", "in_progress", "completed", "blocked", "errored", "unmerged")
TrackerFactory = Callable[[Path, Mapping[str, Any]], Tracker]
FailureProbe = Callable[[Tracker], None]


def run_tracker_contract(factory: TrackerFactory, *, config: Mapping[str, Any] | None = None, failure_probe: FailureProbe | None = None) -> None:
    """Run the shared behavioral contract, raising ``AssertionError`` on failure."""
    tracker = factory(Path("."), config or {})
    declared = set(tracker.operations)
    supported = {operation.name for operation in get_category("trackers").operations}
    unknown = declared - supported
    assert not unknown, f"tracker declares operations absent from the integration contract: {sorted(unknown)}"
    plan = TrackerReference("plan", "contract-plan")
    wave = TrackerReference("wave", "contract-wave")
    task = TrackerReference("task", "contract-task")
    plan_item = tracker.ensure_item(plan, "Plan", None, "pending")
    wave_item = tracker.ensure_item(wave, "Wave", plan, "pending")
    task_item = tracker.ensure_item(task, "Task", wave, "pending")
    assert plan_item and wave_item and task_item, "ensure_item must return an item"
    assert tracker.ensure_item(task, "Task", wave, "pending") == task_item, "ensure_item must be idempotent"
    assert tracker.find_item(TrackerReference("task", "unknown")) is None
    assert tracker.find_item(task) == task_item, "find_item must return the ensured item"
    changed = tracker.update_item(task_item, task, "Updated Task", "Task details")
    assert isinstance(changed, bool), "update_item must return a bool"
    if type(tracker).update_item is Tracker.update_item:
        assert changed is False, "the default update_item must return False"
    assert tracker.update_item(task_item, task, "Updated Task", "Task details") is False, (
        "update_item must be idempotent"
    )
    for status in STATUSES:
        tracker.set_status(task_item, status)
    if failure_probe is not None:
        try:
            failure_probe(tracker)
        except TrackerError:
            pass
        except Exception as exc:
            raise AssertionError(f"tracker leaked {type(exc).__name__} instead of TrackerError") from exc
        else:
            raise AssertionError("failure_probe did not cause a tracker failure")
