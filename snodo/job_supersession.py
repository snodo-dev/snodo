"""Decide which older terminal jobs a newer job with the same identity supersedes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "unmerged"})


def _text(value: Any) -> str:
    return value if isinstance(value, str) and value else ""


def _queues_key(value: Any) -> str | tuple[Any, ...] | None:
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, (list, tuple)):
        return tuple(value) if value else None
    return None


def _identity(row: dict[str, Any]) -> tuple[Any, ...] | None:
    task_ref = _text(row.get("task_ref"))
    plan = _text(row.get("plan"))
    queues = _queues_key(row.get("queues"))
    if row.get("job_type") == "queue":
        return ("queue", queues) if queues is not None else None
    if task_ref:
        return ("task", plan, task_ref)
    if queues is not None:
        return ("queue", queues)
    if plan:
        return ("plan", plan)
    return None


def _time_key(value: Any) -> tuple[int, float, str]:
    if isinstance(value, bool):
        return (0, 0.0, "")
    if isinstance(value, (int, float)):
        return (2, float(value), "")
    if isinstance(value, datetime):
        stamp = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return (2, stamp.timestamp(), "")
    if isinstance(value, str) and value:
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return (2, stamp.timestamp(), "")
        except ValueError:
            return (1, 0.0, value)
    return (0, 0.0, "")


def _order(row: dict[str, Any]) -> tuple[tuple[int, float, str], str]:
    return (_time_key(row.get("created_at")), str(row.get("id")))


def superseded_job_ids(jobs: list[dict[str, Any]]) -> set[str]:
    """Return the ids of older terminal jobs superseded by a newer same-identity job.

    Rows sharing an identity are ordered by ``created_at`` (missing oldest),
    with the larger job id breaking ties. Only the newest row is current;
    older rows are superseded when their status is terminal. The input rows
    are never modified, and no files, clock, or network are read.
    """
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in jobs:
        if not isinstance(row, dict):
            continue
        job_id = row.get("id")
        if job_id is None or job_id == "":
            continue
        identity = _identity(row)
        if identity is None:
            continue
        grouped.setdefault(identity, []).append(row)

    superseded: set[str] = set()
    for group in grouped.values():
        if len(group) < 2:
            continue
        newest = max(group, key=_order)
        for row in group:
            if row is newest:
                continue
            if row.get("status") in TERMINAL_STATUSES:
                superseded.add(row["id"])
    return superseded
