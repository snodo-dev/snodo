"""Assemble the bounded, read-only ``calls`` section of the liveness snapshot."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from snodo.infrastructure.inflight_calls import read_calls
from snodo.infrastructure.liveness_refs import plan_task_ref

MAX_CALLS = 50


def _running_job_id(row) -> str | None:
    if not isinstance(row, dict) or row.get("status") != "running":
        return None
    job_id = row.get("id")
    if not isinstance(job_id, str) or not job_id:
        return None
    if "/" in job_id or "\\" in job_id or ".." in job_id:
        return None
    return job_id


def _running_ticket_id(row) -> str | None:
    if not isinstance(row, dict) or row.get("status") not in ("running", "in_progress"):
        return None
    task_id = row.get("id")
    if not isinstance(task_id, str) or not task_id:
        return None
    if "/" in task_id or "\\" in task_id or ".." in task_id:
        return None
    return task_id


def _started_epoch(value) -> float:
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return float("-inf")


def _entry(call, known_task_ids):
    if not isinstance(call, dict):
        return None, float("-inf")
    call_id = call.get("id")
    if not isinstance(call_id, str) or not call_id:
        return None, float("-inf")
    started_at = call.get("started_at")
    entry = {
        "id": call_id,
        "role": call.get("role", ""),
        "model": call.get("model", ""),
        "task_ref": plan_task_ref(call.get("task_ref"), known_task_ids),
        "started_at": started_at,
    }
    return entry, _started_epoch(started_at)


def collect_calls(
    root, job_rows, now=None, known_task_ids=None, task_rows=None,
) -> list[dict]:
    """Return calls of running jobs and tickets, newest first, deduplicated."""
    try:
        jobs_root = Path(root) / ".snodo" / "jobs"
        tasks_root = Path(root) / ".snodo" / "tasks"
        best: dict[str, tuple[tuple, dict]] = {}

        def add_calls(store_dir, now):
            try:
                calls = read_calls(store_dir, now=now)
            except Exception:
                return
            for call in calls:
                entry, epoch = _entry(call, known_task_ids)
                if entry is None:
                    continue
                rank = (epoch, str(entry["started_at"]), entry["role"],
                        entry["model"], entry["task_ref"])
                current = best.get(entry["id"])
                if current is None or rank > current[0]:
                    best[entry["id"]] = (rank, entry)

        for row in job_rows or ():
            job_id = _running_job_id(row)
            if job_id is None:
                continue
            add_calls(jobs_root / job_id, now)
        try:
            tasks_resolved = tasks_root.resolve()
        except (OSError, ValueError):
            tasks_resolved = None
        if tasks_resolved is not None:
            for row in task_rows or ():
                task_id = _running_ticket_id(row)
                if task_id is None:
                    continue
                task_dir = tasks_root / task_id
                try:
                    if (
                        not task_dir.is_dir()
                        or task_dir.resolve().parent != tasks_resolved
                    ):
                        continue
                except (OSError, ValueError):
                    continue
                add_calls(task_dir, now)
        ordered = sorted(best.values(), key=lambda item: (-item[0][0], item[1]["id"]))
        return [entry for _, entry in ordered[:MAX_CALLS]]
    except Exception:
        return []
