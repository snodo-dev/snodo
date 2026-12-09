"""Bounded, authoritative last-24-hour metrics for dashboard tiles."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

from snodo.dashboard.providers import DashboardDataProvider
from snodo.dashboard.snapshot_tiles import HourPoint, TileMetrics
from snodo.web.flow import _task_records, _timestamp, _was_sent_back

MAX_WINDOW_RECORDS = 500


def _read(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def snapshot_metrics(project_root: str | Path, now: datetime | None = None) -> TileMetrics:
    """Return last-24-hour tile data, preserving unknown values on overflow."""
    root = Path(project_root)
    current = now or datetime.now(timezone.utc)
    current = current.replace(tzinfo=timezone.utc) if current.tzinfo is None else current.astimezone(timezone.utc)
    start = current - timedelta(hours=24)
    hour_start = current.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
    hours = [hour_start + timedelta(hours=i) for i in range(24)]
    points: list[HourPoint] = [{"hour": stamp.isoformat(), "landed": 0} for stamp in hours]

    task_dir = root / ".snodo" / "tasks"
    job_dir = root / ".snodo" / "jobs"
    candidates = []
    for directory, name in ((task_dir, "task"), (job_dir, "job")):
        try:
            candidates.extend((path, name) for path in directory.iterdir() if path.is_dir())
        except OSError:
            continue
    candidates = [(path, kind) for path, kind in candidates
                  if _modified_in_window(path / "state.json", start.timestamp(), current.timestamp())]
    overflow = len(candidates) > MAX_WINDOW_RECORDS
    candidates = candidates[:MAX_WINDOW_RECORDS]
    if overflow:
        return {"landed": None, "hourly": [{"hour": p["hour"], "landed": None} for p in points],
                "first_try_landed": None, "first_try_total": None, "cost": None, "runs_without_cost": None}

    states = _task_records(root)
    tasks = {task.get("task_id"): task for task in DashboardDataProvider(str(root)).get_tasks("")
             if task.get("task_id") and task.get("status") == "completed"}
    completions: dict[str, datetime] = {}
    cost_values: list[float] = []
    missing_cost = 0
    for path, kind in candidates:
        state = _read(path / "state.json")
        if kind == "task":
            continue
        job = _read(path / "task.json")
        task_id = job.get("task_id") or job.get("retry_task_id")
        stamp = _timestamp(state.get("completed_at"))
        if task_id and stamp and start <= stamp <= current:
            if task_id not in completions or stamp > completions[task_id]:
                completions[task_id] = stamp
        if stamp and start <= stamp <= current:
            cost = state.get("total_cost")
            cost_obj = state.get("cost") if isinstance(state.get("cost"), dict) else {}
            cost = cost if isinstance(cost, (int, float)) else cost_obj.get("total")
            usage = state.get("usage") if isinstance(state.get("usage"), list) else []
            if not isinstance(cost, (int, float)):
                values = [row.get("cost") for row in usage if isinstance(row, dict) and isinstance(row.get("cost"), (int, float))]
                cost = sum(values) if values else None
            if isinstance(cost, (int, float)):
                cost_values.append(float(cost))
            else:
                missing_cost += 1

    landed: list[str] = []
    for task_id, task in tasks.items():
        stamp = _timestamp(states.get(task_id, {}).get("completed_at")) or completions.get(task_id)
        if stamp and start <= stamp <= current:
            landed.append(task_id)
            index = int((stamp.replace(minute=0, second=0, microsecond=0) - hour_start).total_seconds() // 3600)
            if 0 <= index < 24:
                points[index]["landed"] = (points[index]["landed"] or 0) + 1
    known = [task_id for task_id in landed if _has_attempt_record(root / ".snodo" / "tasks" / task_id)]
    first = sum(not _was_sent_back(root / ".snodo" / "tasks" / task_id) for task_id in known)
    return {"landed": len(landed), "hourly": points, "first_try_landed": first,
            "first_try_total": len(known), "cost": sum(cost_values), "runs_without_cost": missing_cost}


def _modified_in_window(path: Path, start: float, end: float) -> bool:
    try:
        modified = path.stat().st_mtime
        return start <= modified <= end
    except OSError:
        return False


def _has_attempt_record(task_dir: Path) -> bool:
    state = _read(task_dir / "state.json")
    halt = state.get("halt")
    if isinstance(halt, dict) and isinstance(halt.get("attempts"), dict) and isinstance(halt["attempts"].get("total"), (int, float)):
        return True
    try:
        return any(isinstance((_read(p).get("halt") or {}).get("status"), str) for p in (task_dir / "attempts").glob("*.json"))
    except OSError:
        return False
