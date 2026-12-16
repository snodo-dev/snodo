"""Read-only resolution of the job that owns a task."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def resolve_task_job(project_root: str | Path, plan: str, task_id: str,
                     jobs: list[dict[str, Any]] | None = None,
                     now: datetime | None = None) -> str | None:
    """Resolve task owner, preferring row references, usage records, then queue windows."""
    root = Path(project_root)
    if jobs is None:
        from snodo.dashboard.providers import DashboardDataProvider
        jobs = DashboardDataProvider(str(root)).get_jobs("")
    task_ref = f"{plan}:{task_id}"
    direct = [job for job in jobs if job.get("task_ref") in (task_ref, task_id)]
    if direct:
        return direct[-1].get("job_id")

    jobs_dir = root / ".snodo" / "jobs"
    candidates = []
    for entry in jobs_dir.iterdir() if jobs_dir.is_dir() else ():
        if not entry.is_dir():
            continue
        task_data = _read(entry / "task.json")
        state = _read(entry / "state.json")
        usage = state.get("usage", [])
        if isinstance(usage, list) and any(isinstance(r, dict) and r.get("task_id") == task_id for r in usage):
            candidates.append((entry.name, state.get("started_at", "")))
    if candidates:
        return sorted(candidates, key=lambda item: item[1])[-1][0]

    task_state = _read(root / ".snodo" / "tasks" / task_id / "state.json")
    started = _time(task_state.get("started_at"))
    if started is None:
        return None
    current = now or datetime.now(timezone.utc)
    queues = []
    for entry in jobs_dir.iterdir() if jobs_dir.is_dir() else ():
        if not entry.is_dir():
            continue
        task_data = _read(entry / "task.json")
        state = _read(entry / "state.json")
        if task_data.get("queue_run") is not True:
            continue
        beginning = _time(state.get("started_at")) or _time(state.get("created_at"))
        end = _time(state.get("completed_at")) or current
        if beginning and beginning <= started <= end:
            queues.append((beginning, entry.name))
    return max(queues)[1] if queues else None


def read_job_record(project_root: str | Path, job_id: str) -> dict[str, Any] | None:
    """Read a job's state record without interpreting malformed or missing data."""
    record = _read(Path(project_root) / ".snodo" / "jobs" / job_id / "state.json")
    return record or None


def job_facts(project_root: str | Path, job_id: str, now: float | None = None) -> dict[str, str] | None:
    """Build display facts from the existing job state and task specification."""
    import time

    record = read_job_record(project_root, job_id)
    if record is None:
        return None
    directory = Path(project_root) / ".snodo" / "jobs" / job_id
    spec = _read(directory / "task.json")
    title = next((spec.get(key) for key in ("queue", "queue_name", "name", "task")
                  if isinstance(spec.get(key), str) and spec.get(key).strip()), "")
    start = record.get("started_at") or record.get("created_at")
    end = record.get("completed_at")
    elapsed = ""
    if isinstance(start, (int, float)):
        seconds = max(0, int((end if isinstance(end, (int, float)) else (now if now is not None else time.time())) - start))
        elapsed = f"{seconds // 60}m {seconds % 60}s" if seconds >= 60 else f"{seconds}s"
    return {"job_type": str(record.get("job_type") or ""), "title": title,
            "status": str(record.get("status") or ""), "elapsed": elapsed}
