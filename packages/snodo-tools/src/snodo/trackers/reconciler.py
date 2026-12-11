"""One-way, best-effort reconciliation of plain Snodo plan data to a tracker."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from snodo.trackers.base import TaskStatus, Tracker, TrackerError, TrackerItem, TrackerReference

_STATUSES = {"pending", "in_progress", "completed", "blocked", "errored", "unmerged"}
_MAX_TITLE = 200


@dataclass
class ReconcileSummary:
    """Outcome counters and per-item failures from one reconciliation."""

    created: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    failures: list[dict[str, str]] = field(default_factory=list)


def reconcile_plan(
    plan: Mapping[str, Any], tracker: Tracker, mapping_store: Any, dry_run: bool = False
) -> ReconcileSummary:
    """Mirror plan/wave/task items without reading state back from the tracker.

    ``mapping_store`` is intentionally duck typed: its implementation belongs to
    the foundation layer, while this module is in the tools layer.
    """
    summary = ReconcileSummary()
    plan_name = str(plan.get("name", "plan"))
    tracker_name = str(tracker.config.get("tracker", tracker.__class__.__name__))
    identity = tracker.config.get("tracker_identity", tracker.config.get("identity"))
    if identity is None:
        identity = json.dumps(dict(tracker.config), sort_keys=True, default=str)
    identity = str(identity)
    root_status: TaskStatus = "pending"

    plan_ref = TrackerReference("plan", plan_name)
    plan_title = _short(str(plan.get("intent") or plan_name))
    plan_item = _item(plan_ref, plan_title, None, root_status, plan_name, tracker_name, identity,
                      tracker, mapping_store, summary, dry_run)
    wave_parents: dict[str, TrackerReference] = {}
    for number, wave in enumerate(plan.get("waves", []), start=1):
        wave_id = str(wave.get("id", number))
        wave_ref = TrackerReference("wave", f"{plan_name}:{wave_id}")
        wave_parents[wave_id] = wave_ref
        wave_title = _short(f"{plan_name} — Wave {number}: {wave.get('title', wave_id)}")
        wave_item = _item(wave_ref, wave_title, plan_ref, root_status, plan_name, tracker_name,
                          identity, tracker, mapping_store, summary, dry_run)
        for task in wave.get("tasks", []):
            task_id = str(task.get("id", task)) if isinstance(task, Mapping) else str(task)
            task_data = task if isinstance(task, Mapping) else {}
            status = str(task_data.get("status", plan.get("statuses", {}).get(task_id, "pending")))
            if status not in _STATUSES:
                _failure(summary, f"task:{task_id}", f"Invalid task status: {status}")
                continue
            ref = TrackerReference("task", f"{plan_name}:{task_id}")
            title = _short(f"{task_id}: {task_data.get('title', task_id)}")
            _item(ref, title, wave_ref, status, plan_name, tracker_name, identity,
                  tracker, mapping_store, summary, dry_run)
    return summary


def _item(ref: TrackerReference, title: str, parent: TrackerReference | None, status: TaskStatus,
          plan: str, tracker_name: str, identity: str, tracker: Tracker, store: Any,
          summary: ReconcileSummary, dry_run: bool) -> TrackerItem | None:
    label = f"{ref.kind}:{ref.id}"
    try:
        entry = store.get_entry(tracker_name, identity, plan, ref.kind, ref.id)
        item = TrackerItem(str(entry["key"]), str(entry.get("url", ""))) if entry else None
        if item is None:
            item = tracker.find_item(ref)
        if item is None:
            if dry_run:
                summary.created += 1
                return None
            item = tracker.ensure_item(ref, title, parent, status)
            summary.created += 1
            store.put_entry(tracker_name, identity, plan, ref.kind, ref.id,
                            item.key, item.url, status)
            return item
        previous = entry.get("status") if entry else None
        if previous != status:
            if dry_run:
                summary.updated += 1
            else:
                tracker.set_status(item, status)
                summary.updated += 1
                store.put_entry(tracker_name, identity, plan, ref.kind, ref.id,
                                item.key, item.url, status)
        else:
            summary.unchanged += 1
            if not entry and not dry_run:
                store.put_entry(tracker_name, identity, plan, ref.kind, ref.id,
                                item.key, item.url, status)
        return item
    except Exception as exc:  # plugins may raise errors beyond TrackerError
        _failure(summary, label, str(exc))
        return None


def _failure(summary: ReconcileSummary, item: str, error: str) -> None:
    summary.failed += 1
    summary.failures.append({"item": item, "error": error})


def _short(value: str) -> str:
    return value if len(value) <= _MAX_TITLE else value[: _MAX_TITLE - 1].rstrip() + "…"
