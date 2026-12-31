"""Read-only last-24-hour counters for one local Snodo project.

Plan/task movement uses job ``state.json`` started/completed/created timestamps
and, as a fallback for plans without jobs, plan/status file modification times.
Commits use local git commit timestamps across all refs. Recon counters use the
persisted recon-run records and their effective dashboard states. Review
counters use the review records of the snodo home.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

from snodo import job_supersession
from snodo.infrastructure import review_runs
from snodo.infrastructure.job_summary import read_job_summary
from snodo.infrastructure.plan_yaml import read_plan_yaml
from snodo.job_supersession import superseded_job_ids
from snodo.tools.git import open_repo
from snodo.web.recon_runs import project_recon_runs

_ORIGINAL_SUPERSEDED = superseded_job_ids

UNAVAILABLE = {"available": False, "reason": "unavailable"}


def _superseded_ids(jobs: list[dict[str, Any]]) -> set[str]:
    rule = superseded_job_ids
    if rule is _ORIGINAL_SUPERSEDED:
        rule = job_supersession.superseded_job_ids
    return rule(jobs)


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


def project_review_records(project_path: str | Path) -> list[review_runs.ReviewRecord] | None:
    """Return one project's review records, or None when the store is unreadable."""
    try:
        directory = review_runs.reviews_dir()
        if directory.exists():
            if not directory.is_dir():
                return None
            for entry in directory.iterdir():
                if entry.name.endswith(".json") and not entry.name.startswith("."):
                    entry.read_bytes()
        records = review_runs.list_review_runs(project_path)
        return list(records)
    except Exception:
        return None


def _review_counters(project_path: str | Path, cutoff: float) -> dict[str, Any]:
    """Count review runs in the window, preserving unavailable for unreadable records."""
    records = project_review_records(project_path)
    if records is None:
        return UNAVAILABLE.copy()
    running = completed = count = 0
    for record in records:
        status = record["status"]
        if status == review_runs.STATUS_RUNNING:
            running += 1
            count += 1
            continue
        started = _timestamp(record.get("started_at"))
        if started is not None and started >= cutoff:
            count += 1
        if status == review_runs.STATUS_COMPLETE:
            ended = _timestamp(record.get("ended_at"))
            if ended is not None and ended >= cutoff:
                completed += 1
    return {"count": count, "running": running, "completed": completed}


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

        outside_candidates: dict[str, list[tuple[tuple[float, str], str, str]]] = {}
        job_rows: list[dict[str, Any]] = []
        jobs_dir = snodo / "jobs"
        for job in jobs_dir.iterdir() if jobs_dir.is_dir() else ():
            if not job.is_dir():
                continue
            summary = read_job_summary(job)
            if summary is None:
                continue
            task_id = summary.get("task_id") or summary.get("retry_task_id")
            ref = str(task_id or "")
            owner = str(summary.get("plan_name") or "")
            plan = owner or str(summary.get("task_plan") or "")
            queues = summary.get("queues") if summary.get("queue_run") else None
            if queues is None:
                queues = summary.get("queues")
            job_type = summary.get("job_type") or summary.get("task_job_type")
            if not job_type:
                job_type = "plan" if owner else ("queue" if (summary.get("queue_run") or queues) else "task")
            job_rows.append({
                "id": job.name,
                "status": summary.get("status"),
                "created_at": summary.get("created_at"),
                "task_ref": "" if job_type in {"plan", "queue"} else ref,
                "plan": plan,
                "queues": queues,
                "job_type": job_type,
            })
            stamps = [_timestamp(summary.get(key)) for key in ("created_at", "started_at", "completed_at")]
            if not any(value is not None and value >= cutoff for value in stamps):
                continue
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
            if not owner and ref and ref not in all_tasks:
                status = summary.get("status")
                if isinstance(status, str):
                    created = _timestamp(summary.get("created_at"))
                    key = (created if created is not None else float("-inf"), job.name)
                    outside_candidates.setdefault(ref, []).append((key, job.name, status))

        try:
            superseded_ids = {str(value) for value in _superseded_ids(job_rows)}
        except Exception:
            superseded_ids = set()
        outside_tasks: dict[str, str] = {}
        superseded_refs: set[str] = set()
        superseded_tasks = 0
        for ref, candidates in outside_candidates.items():
            _, current_id, current_status = max(candidates, key=lambda item: item[0])
            for _, candidate_id, _ in candidates:
                if candidate_id in superseded_ids:
                    superseded_tasks += 1
            outside_tasks[ref] = current_status
            if current_id in superseded_ids:
                superseded_refs.add(ref)

        recent_tasks = {
            ref: status for ref, (plan, status) in all_tasks.items() if plan in recent_plans
        }
        recent_tasks.update(outside_tasks)
        task_statuses.update(
            status for ref, status in recent_tasks.items()
            if status and ref not in superseded_refs
        )
        try:
            repo = open_repo(str(root))
            # --since-as-filter is a hard date filter, not a traversal cutoff:
            # it still reaches recent commits behind an older-dated tip (clock
            # skew) while keeping old commits out of GitPython. Keep the
            # committed_date check for exact boundary and future-date behavior.
            if cutoff >= 100_000_000:
                recent = repo.iter_commits(
                    "--all", since_as_filter=f"@{math.floor(cutoff)}"
                )
            else:
                recent = repo.iter_commits("--all")
            commits = sum(1 for commit in recent if commit.committed_date >= cutoff)
        except Exception:
            commits = UNAVAILABLE.copy()
        moved = bool(recent_plans or recent_tasks or (isinstance(commits, int) and commits))
        recons = _recon_counters(root, cutoff, now)
        reviews = _review_counters(root, cutoff)
        tasks = {"total": len(recent_tasks), "by_status": dict(task_statuses)}
        if superseded_tasks:
            tasks["superseded"] = superseded_tasks
        return {
            "active": moved,
            "plans_queues": {"plans": len(recent_plans), "queues": len({queue_map.get(name) for name in recent_plans if queue_map.get(name)})},
            "waves": sum(len(_plan_waves(plan)) for plan in plan_dirs if plan.name in recent_plans),
            "tasks": tasks,
            "recons": recons,
            "reviews": reviews,
            "commits": commits,
        }
    except (OSError, PermissionError):
        return {key: UNAVAILABLE.copy() for key in ("active", "plans_queues", "waves", "tasks", "recons", "reviews", "commits")}


def _plan_waves(plan: Path) -> list[Any]:
    try:
        data = read_plan_yaml(plan / "plan.yml") or {}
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
