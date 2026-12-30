"""Settle old running task records from the jobs that ran them.

A task record keeps the job that started it in ``job_id``. When that job has
ended, the task record can still say ``running``; its end state is already on
disk under ``.snodo/jobs/<job_id>/state.json``. This module copies only the
job's terminal status and end time into such a record, using the same atomic
update as the other task-record writers.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from snodo.infrastructure import state as _state

atomic_update_json = _state.atomic_update_json
_DEFAULT_ATOMIC_UPDATE = atomic_update_json

_logger = logging.getLogger(__name__)

_RUNNING = "running"

#: Job statuses that end a job and that task records already know. A job
#: status outside this set (``cancelled`` included) is not copied.
_SETTLED_TASK_STATUSES = frozenset({"completed", "failed", "unmerged"})


def _timestamp(value: Any) -> float | None:
    """Epoch seconds for a numeric or ISO timestamp, or None when invalid."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    return None


def _read_json_object(path: Path) -> dict[str, Any] | None:
    """Read a JSON object without letting one broken file stop a scan."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _job_id_for(record: dict[str, Any]) -> str | None:
    """Return a plain job directory name, rejecting path-like values."""
    job_id = record.get("job_id")
    if (
        not isinstance(job_id, str)
        or not job_id
        or job_id in (".", "..")
        or "/" in job_id
        or "\\" in job_id
        or ".." in job_id
    ):
        return None
    return job_id


def _task_started_at(record: dict[str, Any]) -> float | None:
    """The timestamp a task record started, falling back to its creation time."""
    for key in ("started_at", "created_at"):
        if key in record:
            parsed = _timestamp(record.get(key))
            if parsed is not None:
                return parsed
    return None


def _ended_job(
    jobs_dir: Path,
    job_id: str,
    cache: dict[str, dict[str, Any] | None],
) -> dict[str, Any] | None:
    """Read and cache one job state; None when missing, unreadable or not ended."""
    if job_id not in cache:
        cache[job_id] = _read_json_object(jobs_dir / job_id / "state.json")
    job = cache[job_id]
    if job is None:
        return None
    if job.get("status") not in _SETTLED_TASK_STATUSES:
        return None
    if _timestamp(job.get("completed_at")) is None:
        return None
    return job


def settle_finished_records(project_root: str | Path) -> int:
    """Copy finished-job status and end time into old running task records.

    Task records without a job, whose job is gone or still running, whose job
    ended with a status a task record does not know, or that started at or
    after the job's end are left untouched. A record that changes while it is
    being scanned is re-read under the update lock and kept if it is no longer
    a matching running record.

    Returns the number of task records changed.
    """
    snodo_dir = Path(project_root) / ".snodo"
    tasks_dir = snodo_dir / "tasks"
    jobs_dir = snodo_dir / "jobs"
    if not tasks_dir.is_dir():
        return 0

    job_cache: dict[str, dict[str, Any] | None] = {}
    changed = 0

    try:
        entries = sorted(tasks_dir.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return 0

    for task_dir in entries:
        try:
            if not task_dir.is_dir():
                continue
        except OSError:
            continue

        record = _read_json_object(task_dir / "state.json")
        if record is None or record.get("status") != _RUNNING:
            continue

        job_id = _job_id_for(record)
        if job_id is None:
            continue

        job = _ended_job(jobs_dir, job_id, job_cache)
        if job is None:
            continue

        job_status = job["status"]
        job_completed_at = job["completed_at"]
        job_end = _timestamp(job_completed_at)
        if job_end is None:
            continue

        started = _task_started_at(record)
        if started is not None and not started < job_end:
            continue

        updated = [False]

        def _update(current: dict[str, Any]) -> None:
            if current.get("status") != _RUNNING:
                return
            if _job_id_for(current) != job_id:
                return
            current_started = _task_started_at(current)
            if current_started is not None and not current_started < job_end:
                return
            current["status"] = job_status
            current["completed_at"] = job_completed_at
            updated[0] = True

        # Honor a replacement of either the shared helper or this module's
        # alias (both names are used by tests and callers elsewhere).
        writer = atomic_update_json
        if writer is _DEFAULT_ATOMIC_UPDATE:
            writer = _state.atomic_update_json
        try:
            writer(task_dir, "state.json", _update, strict=True)
        except (OSError, ValueError, TypeError) as exc:
            _logger.debug("Could not settle task record %s: %s", task_dir.name, exc)
            continue
        if updated[0]:
            changed += 1

    return changed
