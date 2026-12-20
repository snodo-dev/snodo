"""Review outcomes and model usage for time-based protocol cohorts.

This module is read-only. It takes the project root and the cohort windows
built by :mod:`snodo.protocol_cohorts`, reads the project's audit log and task
state records, and returns plain data. Cohorts are time-based periods around
saved protocol backups, not protocol versions.

Review outcomes use the same audit-log reading rules as ``snodo task report``:
``task_merged`` and ``human_review_recorded`` events are keyed by merge
identity (the merge commit SHA, falling back to ``task_ref``), and a review
without a matching ``task_merged`` event still counts as a merged unit.

Usage is read from each task's own ``state.json`` and never from the job's
copy, so a call written to both files is counted once. A missing measurement
stays ``None`` rather than becoming zero, and a task with no known value for a
measurement is counted in ``missing_counts``. A rate or average over an empty
set is ``None``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from snodo.cli.commands.task_cmd import VALID_VERDICTS, _merge_identity
from snodo.infrastructure.audit import iter_audit_history


#: Measures summed per task and per window.
USAGE_MEASURES = ("input_tokens", "output_tokens", "duration_ms", "cost")

#: Field aliases used by usage records, in preference order.
_USAGE_FIELDS = {
    "input_tokens": ("input_tokens", "prompt_tokens"),
    "output_tokens": ("output_tokens", "completion_tokens"),
    "duration_ms": ("duration_ms",),
    "cost": ("cost",),
}


def _read_task_state(task_dir: Path) -> dict[str, Any] | None:
    try:
        value = json.loads((task_dir / "state.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _load_task_states(root: Path) -> tuple[dict[str, dict[str, Any]], dict[Any, str]]:
    """Load task state records and an id/alias -> canonical id lookup."""
    states: dict[str, dict[str, Any]] = {}
    lookup: dict[Any, str] = {}
    tasks_dir = root / ".snodo" / "tasks"
    try:
        children = sorted(tasks_dir.iterdir())
    except OSError:
        return states, lookup
    for child in children:
        if not child.is_dir():
            continue
        state = _read_task_state(child)
        if state is None:
            continue
        canonical = child.name
        states[canonical] = state
        lookup[canonical] = canonical
        for key in ("task_id", "task_ref"):
            value = state.get(key)
            if isinstance(value, str) and value:
                lookup.setdefault(value, canonical)
    return states, lookup


def _event_parts(event: Any) -> tuple[Any, dict[str, Any]]:
    if isinstance(event, Mapping):
        event_type = event.get("event_type")
        data = event.get("data")
    else:
        event_type = getattr(event, "event_type", None)
        data = getattr(event, "data", None)
    return event_type, data if isinstance(data, dict) else {}


def _load_events(root: Path) -> list[Any]:
    return list(iter_audit_history(root / ".snodo" / "audit.log"))


def _normalize_windows(windows: Any) -> list[Mapping[str, Any]]:
    if isinstance(windows, Mapping):
        if "windows" in windows:
            raw = windows.get("windows")
        elif "item_ids" in windows or "start" in windows or "end" in windows:
            raw = [windows]
        else:
            raw = []
    else:
        raw = windows
    if raw is None:
        return []
    return [window for window in raw if isinstance(window, Mapping)]


def _parse_time(value: Any) -> datetime | None:
    """Normalize a timestamp to UTC, returning ``None`` when invalid."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return None


def _in_window(moment: datetime | None, window: Mapping[str, Any]) -> bool:
    if moment is None:
        return False
    start = _parse_time(window.get("start"))
    end = _parse_time(window.get("end"))
    if start is not None and moment < start:
        return False
    if end is not None and moment >= end:
        return False
    return True


def _lookup_task(lookup: dict[Any, str], candidate: Any) -> str | None:
    if candidate is None or candidate == "":
        return None
    try:
        return lookup.get(candidate)
    except TypeError:
        return None


def _resolve_task(
    data: Mapping[str, Any],
    identity: Any,
    merged_task: Mapping[Any, Any],
    lookup: dict[Any, str],
) -> str | None:
    candidates: list[Any] = []
    if identity:
        candidates.append(merged_task.get(identity))
    candidates.extend((data.get("task_ref"), data.get("task_id"), identity))
    for candidate in candidates:
        canonical = _lookup_task(lookup, candidate)
        if canonical is not None:
            return canonical
    return None


def _usage_number(record: Mapping[str, Any], measure: str) -> int | float | None:
    for key in _USAGE_FIELDS[measure]:
        value = record.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        return value
    return None


def _task_usage(state: Mapping[str, Any] | None) -> dict[str, Any]:
    """Sum one task's usage records, keeping an unknown measure as ``None``."""
    usage = state.get("usage") if isinstance(state, Mapping) else None
    records = (
        [record for record in usage if isinstance(record, Mapping)]
        if isinstance(usage, list)
        else []
    )
    totals: dict[str, Any] = {measure: None for measure in USAGE_MEASURES}
    for record in records:
        for measure in USAGE_MEASURES:
            value = _usage_number(record, measure)
            if value is None:
                continue
            current = totals[measure]
            totals[measure] = value if current is None else current + value
    return {"calls": len(records), **totals}


def _window_usage(
    task_ids: list[Any], states: Mapping[str, dict[str, Any]]
) -> dict[str, Any]:
    per_task = {task_id: _task_usage(states.get(task_id)) for task_id in task_ids}
    totals: dict[str, Any] = {
        "calls": sum(usage["calls"] for usage in per_task.values())
    }
    averages: dict[str, Any] = {}
    missing_counts: dict[str, int] = {}
    for measure in USAGE_MEASURES:
        known = [
            usage[measure]
            for usage in per_task.values()
            if usage[measure] is not None
        ]
        totals[measure] = sum(known) if known else None
        averages[measure] = (sum(known) / len(known)) if known else None
        missing_counts[measure] = sum(
            1 for usage in per_task.values() if usage[measure] is None
        )
    return {
        "tasks": per_task,
        "totals": totals,
        "averages": averages,
        "missing_counts": missing_counts,
        "tasks_with_missing_values": sum(
            1
            for usage in per_task.values()
            if any(usage[measure] is None for measure in USAGE_MEASURES)
        ),
    }


def review_and_usage_by_cohort(
    project_root: str | Path,
    windows: Any,
) -> dict[str, Any]:
    """Return review outcomes and usage per time-based cohort window.

    ``project_root`` is the project directory. ``windows`` is the list of
    cohort windows returned by :func:`snodo.protocol_cohorts.build_protocol_cohorts`
    (the full cohort result is accepted too). Each window's ``item_ids`` place
    its tasks; if no window carries ``item_ids``, tasks are placed by their
    ``completed_at`` value against the window bounds.

    The result is plain data::

        {
            "cohort_basis": "time-based",
            "cohort_note": "...",
            "windows": [{
                "start": ..., "end": ...,
                "task_ids": [...], "task_count": n,
                "review_outcomes": {
                    "accepted": n, "amended": n, "discarded": n,
                    "unreviewed": n, "reviewed": n, "total": n,
                    "acceptance_rate": float | None,
                },
                "usage": {
                    "tasks": {task_id: {"calls": n, "input_tokens": ...,
                                        "output_tokens": ..., "duration_ms": ...,
                                        "cost": ...}},
                    "totals": {"calls": n, ...},
                    "averages": {...},
                    "missing_counts": {...},
                    "tasks_with_missing_values": n,
                },
            }],
            "unmatched_review_count": n,
            "unmatched_review_ids": [...],
        }

    Review outcomes count merged units by merge identity. A review record that
    cannot be matched to a known task (from task state or a cohort window) is
    counted in ``unmatched_review_count`` and is not folded into a window.
    Usage reads task state records only, so a call persisted to both the job
    and task state is counted once. Unknown measurements are ``None``, never
    zero; ``missing_counts`` counts the tasks with no known value for each
    measurement. Rates and averages over an empty set are ``None``.
    """
    root = Path(project_root)
    raw_windows = _normalize_windows(windows)
    states, lookup = _load_task_states(root)
    events = _load_events(root)

    # Cohort item ids are tasks even when their state record is missing, so a
    # review naming one can still be matched to that task.
    window_items: list[list[Any]] = []
    has_item_ids = False
    for window in raw_windows:
        items = window.get("item_ids") if "item_ids" in window else None
        if isinstance(items, list):
            has_item_ids = True
            copied = list(items)
        else:
            copied = []
        window_items.append(copied)
        for item in copied:
            if _lookup_task(lookup, item) is None:
                try:
                    lookup[item] = item
                except TypeError:
                    pass

    assigned: dict[Any, int] = {}
    window_task_ids: list[list[Any]] = []
    for index, items in enumerate(window_items):
        task_ids: list[Any] = []
        for item in items:
            task_id = _lookup_task(lookup, item)
            if task_id is None:
                task_id = item
            if task_id in assigned:
                continue
            assigned[task_id] = index
            task_ids.append(task_id)
        window_task_ids.append(task_ids)

    if not has_item_ids:
        for task_id, state in states.items():
            if task_id in assigned:
                continue
            completed = _parse_time(state.get("completed_at"))
            for index, window in enumerate(raw_windows):
                if _in_window(completed, window):
                    assigned[task_id] = index
                    window_task_ids[index].append(task_id)
                    break

    merged_task: dict[Any, Any] = {}
    merge_events: list[tuple[Any, dict[str, Any]]] = []
    review_verdicts: dict[Any, str] = {}
    review_events: list[tuple[Any, dict[str, Any]]] = []
    for event in events:
        event_type, data = _event_parts(event)
        op = data.get("op") or event_type
        if op == "task_merged":
            identity = _merge_identity(data)
            if not identity:
                continue
            task_ref = data.get("task_ref") or data.get("task_id")
            if task_ref:
                merged_task[identity] = task_ref
            merge_events.append((identity, data))
        elif op == "human_review_recorded":
            identity = _merge_identity(data)
            verdict = data.get("verdict")
            if identity and verdict:
                review_verdicts[identity] = str(verdict).lower()
            review_events.append((identity, data))

    unit_task: dict[Any, str] = {}
    for identity, data in merge_events:
        task_id = _resolve_task(data, identity, merged_task, lookup)
        if task_id is not None:
            unit_task[identity] = task_id
    for identity, data in review_events:
        if not identity or not data.get("verdict"):
            continue
        task_id = _resolve_task(data, identity, merged_task, lookup)
        if task_id is not None:
            unit_task.setdefault(identity, task_id)

    unmatched_review_ids: list[Any] = []
    for identity, data in review_events:
        if _resolve_task(data, identity, merged_task, lookup) is None:
            unmatched_review_ids.append(
                identity or data.get("task_ref") or data.get("task_id") or ""
            )

    result_windows: list[dict[str, Any]] = []
    for index, window in enumerate(raw_windows):
        task_ids = window_task_ids[index]
        units = [
            identity
            for identity, task_id in unit_task.items()
            if assigned.get(task_id) == index
        ]
        accepted = sum(
            1 for identity in units if review_verdicts.get(identity) == "accepted"
        )
        amended = sum(
            1 for identity in units if review_verdicts.get(identity) == "amended"
        )
        discarded = sum(
            1 for identity in units if review_verdicts.get(identity) == "discarded"
        )
        reviewed = sum(
            1
            for identity in units
            if review_verdicts.get(identity) in VALID_VERDICTS
        )
        unreviewed = max(0, len(units) - reviewed)
        acceptance_rate = (accepted / reviewed) if reviewed > 0 else None
        result_windows.append(
            {
                "start": window.get("start"),
                "end": window.get("end"),
                "task_ids": task_ids,
                "task_count": len(task_ids),
                "review_outcomes": {
                    "accepted": accepted,
                    "amended": amended,
                    "discarded": discarded,
                    "unreviewed": unreviewed,
                    "reviewed": reviewed,
                    "total": len(units),
                    "acceptance_rate": acceptance_rate,
                },
                "usage": _window_usage(task_ids, states),
            }
        )

    return {
        "cohort_basis": "time-based",
        "cohort_note": (
            "Cohorts are time-based periods around protocol backups, "
            "not protocol versions."
        ),
        "windows": result_windows,
        "unmatched_review_count": len(unmatched_review_ids),
        "unmatched_review_ids": unmatched_review_ids,
    }
