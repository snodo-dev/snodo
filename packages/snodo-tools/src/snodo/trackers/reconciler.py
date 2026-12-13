"""One-way, best-effort reconciliation of plain Snodo plan data to a tracker."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from snodo.trackers.base import TaskStatus, Tracker, TrackerItem, TrackerReference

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
    _item(plan_ref, _short(plan_name), _description(plan.get("intent")), None,
          root_status, plan_name, tracker_name, identity, tracker, mapping_store,
          summary, dry_run)
    for number, wave in enumerate(plan.get("waves", []), start=1):
        wave_id = str(wave.get("id", number))
        wave_ref = TrackerReference("wave", f"{plan_name}:{wave_id}")
        wave_title = f"{plan_name} — Wave {number}"
        if title := wave.get("title"):
            wave_title += f": {title}"
        _item(wave_ref, _short(wave_title), _description(wave.get("description")),
              plan_ref, root_status, plan_name, tracker_name, identity, tracker,
              mapping_store, summary, dry_run)
        for task in wave.get("tasks", []):
            task_id = str(task.get("id", task)) if isinstance(task, Mapping) else str(task)
            task_data = task if isinstance(task, Mapping) else {}
            status = str(task_data.get("status", plan.get("statuses", {}).get(task_id, "pending")))
            if status not in _STATUSES:
                _failure(summary, f"task:{task_id}", f"Invalid task status: {status}")
                continue
            ref = TrackerReference("task", f"{plan_name}:{task_id}")
            task_title = _short(str(task_data.get("title") or task_id))
            _item(ref, task_title, _description(task_data.get("description")), wave_ref,
                  status, plan_name, tracker_name, identity, tracker, mapping_store,
                  summary, dry_run)
    return summary


def _item(ref: TrackerReference, title: str, description: str | None,
          parent: TrackerReference | None, status: TaskStatus, plan: str,
          tracker_name: str, identity: str, tracker: Tracker, store: Any,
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
            tracker.update_item(item, ref, title, description)
            return item
        previous = entry.get("status") if entry else None
        status_changed = previous != status
        if status_changed:
            if not dry_run:
                tracker.set_status(item, status)
            summary.updated += 1
            if not dry_run:
                store.put_entry(tracker_name, identity, plan, ref.kind, ref.id,
                                item.key, item.url, status)
        elif not entry and not dry_run:
            store.put_entry(tracker_name, identity, plan, ref.kind, ref.id,
                            item.key, item.url, status)
        content_changed = tracker.update_item(item, ref, title, description, dry_run=dry_run)
        if not status_changed:
            if content_changed:
                summary.updated += 1
            else:
                summary.unchanged += 1
        return item
    except Exception as exc:  # plugins may raise errors beyond TrackerError
        _failure(summary, label, str(exc))
        return None


def _failure(summary: ReconcileSummary, item: str, error: str) -> None:
    summary.failed += 1
    summary.failures.append({"item": item, "error": error})


def _description(value: Any) -> str | None:
    return str(value) if value else None


def _short(value: str) -> str:
    return value if len(value) <= _MAX_TITLE else value[: _MAX_TITLE - 1].rstrip() + "…"
