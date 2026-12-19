"""Read-only last-24-hour counters for one local Snodo project.

Plan/task movement uses job ``state.json`` started/completed/created timestamps
and, as a fallback for plans without jobs, plan/status file modification times.
Commits use local git commit timestamps across all refs. Recon counters use the
persisted recon-run records and their effective dashboard states.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

from snodo.tools.git import open_repo
from snodo.web.recon_runs import project_recon_runs

UNAVAILABLE = {"available": False, "reason": "unavailable"}


def _timestamp(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        with path.open(encoding="utf-8") as stream:
            value = json.load(stream)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def project_now_counters(project_path: str | Path, now: datetime | float) -> dict[str, Any]:
    """Calculate one project's activity counters without modifying its files."""
    if isinstance(now, datetime):
        cutoff = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).timestamp() - 86400
    else:
        cutoff = float(now) - 86400
    root = Path(project_path)
    snodo = root / ".snodo"
    try:
        if not root.is_dir() or not snodo.is_dir():
            raise OSError("project directory unavailable")
        plans_dir = snodo / "plans"
        queue_file = snodo / "queues.json"
        queues_data = _read_json(queue_file) if queue_file.exists() else None
        queue_map = queues_data if isinstance(queues_data, dict) else {}
        plan_dirs = [p for p in plans_dir.iterdir() if p.is_dir()] if plans_dir.is_dir() else []
        plan_names = {plan.name for plan in plan_dirs}
        recent_plans: set[str] = set()
        task_statuses: Counter[str] = Counter()
        all_tasks: dict[str, tuple[str, str]] = {}
        for plan in plan_dirs:
            status_path = plan / "status.json"
            status_data = _read_json(status_path) or {}
            tasks = status_data.get("tasks", {})
            if isinstance(tasks, dict):
                for task_id, entry in tasks.items():
                    status = entry if isinstance(entry, str) else (entry.get("status") if isinstance(entry, dict) else None)
                    all_tasks[f"{plan.name}:{task_id}"] = (plan.name, status) if isinstance(status, str) else (plan.name, "")
            try:
                if status_path.stat().st_mtime >= cutoff:
                    recent_plans.add(plan.name)
            except OSError:
                pass

        outside_tasks: dict[str, str] = {}
        if plan_dirs:
            jobs_dir = snodo / "jobs"
            for job in jobs_dir.iterdir() if jobs_dir.is_dir() else ():
                if not job.is_dir():
                    continue
                state = _read_json(job / "state.json")
                task = _read_json(job / "task.json")
                if not state or not task:
                    continue
                task_id = task.get("task_id") or task.get("retry_task_id")
                ref = str(task_id or "")
                stamps = [_timestamp(state.get(key)) for key in ("created_at", "started_at", "completed_at")]
                if not any(value is not None and value >= cutoff for value in stamps):
                    continue
                owner = str(task.get("plan_name") or "")
                if owner in plan_names:
                    recent_plans.add(owner)
                start = 0
                while True:
                    colon = ref.find(":", start)
                    if colon == -1:
                        break
                    if ref[:colon] in plan_names:
                        recent_plans.add(ref[:colon])
                    start = colon + 1
                if not owner and ref and ref not in all_tasks and ref not in outside_tasks:
                    status = state.get("status")
                    if isinstance(status, str):
                        outside_tasks[ref] = status

        recent_tasks = {
            ref: status for ref, (plan, status) in all_tasks.items() if plan in recent_plans
        }
        recent_tasks.update(outside_tasks)
        task_statuses.update(status for status in recent_tasks.values() if status)
        try:
            repo = open_repo(str(root))
            # --since-as-filter is a hard date filter, not a traversal cutoff:
            # it still reaches recent commits behind an older-dated tip (clock
            # skew) while keeping old commits out of GitPython. Keep the
            # committed_date check for exact boundary and future-date behavior.
            recent = repo.iter_commits(
                "--all", since_as_filter=f"@{math.floor(cutoff)}"
            )
            commits = sum(1 for commit in recent if commit.committed_date >= cutoff)
        except Exception:
            commits = UNAVAILABLE.copy()
        moved = bool(recent_plans or recent_tasks or (isinstance(commits, int) and commits))
        recons = _recon_counters(root, cutoff, now)
        return {
            "active": moved,
            "plans_queues": {"plans": len(recent_plans), "queues": len({queue_map.get(name) for name in recent_plans if queue_map.get(name)})},
            "waves": sum(len(_plan_waves(plan)) for plan in plan_dirs if plan.name in recent_plans),
            "tasks": {"total": len(recent_tasks), "by_status": dict(task_statuses)},
            "recons": recons,
            "commits": commits,
        }
    except (OSError, PermissionError):
        return {key: UNAVAILABLE.copy() for key in ("active", "plans_queues", "waves", "tasks", "recons", "commits")}


def _plan_waves(plan: Path) -> list[Any]:
    try:
        import yaml
        data = yaml.safe_load((plan / "plan.yml").read_text(encoding="utf-8")) or {}
        waves = data.get("waves", [])
        return waves if isinstance(waves, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _recon_counters(root: Path, cutoff: float, now: datetime | float) -> dict[str, int] | dict[str, str | bool]:
    """Count recon runs in the window, preserving unavailable for unreadable records."""
    directory = root / ".snodo" / "recons"
    try:
        if directory.exists():
            # The recon reader skips I/O failures; preflight so those remain unavailable.
            for run in directory.iterdir():
                if run.is_dir() and (run / "state.json").exists():
                    (run / "state.json").read_bytes()
    except OSError:
        return UNAVAILABLE.copy()

    records = project_recon_runs(root, now)
    running = sum(record["state"] == "running" for record in records)
    completed = sum(
        record["state"] == "completed"
        and (stamp := _timestamp(record.get("completed_at"))) is not None
        and stamp >= cutoff
        for record in records
    )
    count = sum(
        record["state"] == "running"
        or ((stamp := _timestamp(record.get("created_at"))) is not None and stamp >= cutoff)
        for record in records
    )
    return {"count": count, "running": running, "completed": completed}
