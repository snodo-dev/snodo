"""Read-only, last-24-hour activity tree for one Snodo project."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from snodo import job_supersession
from snodo.dashboard.providers import DashboardDataProvider
from snodo.dashboard.stop_words import stop_label
from snodo.infrastructure import review_runs
from snodo.job_supersession import superseded_job_ids
from snodo.web.now_counters import project_review_records
from snodo.web.recon_runs import project_recon_runs

WINDOW_SECONDS = 24 * 60 * 60
_AUDIT_TAIL_BYTES = 256 * 1024
_ORIGINAL_SUPERSEDED = superseded_job_ids
_STOPPED_STATUSES = frozenset({"failed", "blocked", "errored"})
_TASK_PLAN_KEYS = ("plan_name", "task_plan", "plan")
_TASK_RECORD_CACHE_MAX = 20_000
_task_record_cache: dict[
    Path, tuple[tuple[int, int, int] | None, dict[str, Any] | None]
] = {}
_task_record_cache_lock = threading.Lock()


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
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.timestamp()
        except ValueError:
            return None
    return None


def _queue_by_plan(root: Path) -> dict[str, str]:
    """Read queue origins from a bounded, lock-free audit-log tail."""
    path = root / ".snodo" / "audit.log"
    queues: dict[str, str] = {}
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            window = min(size, _AUDIT_TAIL_BYTES)
            stream.seek(size - window)
            if window < size:
                stream.readline()  # Discard a possibly partial first record.
            raw = stream.read()
    except OSError:
        return queues

    lines = raw.splitlines()
    if raw and not raw.endswith(b"\n"):
        lines = lines[:-1]  # Ignore a record still being appended.
    for line in lines:
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(event, dict) or event.get("event_type") != "plan_run":
            continue
        data = event.get("data") or {}
        if not isinstance(data, dict):
            continue
        name = data.get("plan_name") or data.get("name")
        if not name:
            continue
        queue = data.get("queue") if data.get("trigger") == "queue" else None
        if queue:
            queues[str(name)] = str(queue)
        else:
            queues.pop(str(name), None)
    return queues


def _job_rule_rows(
    root: Path,
    jobs: list[dict[str, Any]],
    states: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build the identity rows the supersession rule reads from job entries."""
    del root, states
    rows: list[dict[str, Any]] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        job_id = job.get("job_id") or job.get("id")
        if job_id is None or job_id == "":
            continue
        plan = job.get("plan") or ""
        queues = job.get("queues")
        job_type = job.get("job_type")
        if not job_type:
            job_type = "queue" if queues else ("plan" if plan else "task")
        task_ref = job.get("task_ref") or ""
        if job_type in {"plan", "queue"}:
            task_ref = ""
        rows.append({
            "id": str(job_id),
            "status": job.get("status"),
            "created_at": job.get("created_at"),
            "task_ref": task_ref,
            "plan": plan,
            "queues": queues,
            "job_type": job_type,
        })
    return rows


def _is_stopped_status(status: Any) -> bool:
    return str(status or "").strip().lower() in _STOPPED_STATUSES


def _read_task_record(path: Path) -> dict[str, Any] | None:
    try:
        stat = path.stat()
        signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    except OSError:
        signature = None
    with _task_record_cache_lock:
        cached = _task_record_cache.get(path)
        if cached is not None and cached[0] == signature:
            return cached[1]
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        record = None
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    else:
        record = value if isinstance(value, dict) else None
    with _task_record_cache_lock:
        if path not in _task_record_cache and len(_task_record_cache) >= _TASK_RECORD_CACHE_MAX:
            _task_record_cache.pop(next(iter(_task_record_cache)))
        _task_record_cache[path] = (signature, record)
    return record


def _record_plan(record: dict[str, Any]) -> str | None:
    for key in _TASK_PLAN_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _elapsed_between(start: Any, end: Any) -> int | None:
    started = _timestamp(start)
    completed = _timestamp(end)
    if started is None or completed is None:
        return None
    return max(0, int(completed - started))


def _job_matches_plan(job: dict[str, Any], plan_name: str | None) -> bool:
    job_plan = str(job.get("plan") or "")
    if plan_name is None:
        return not job_plan
    return not job_plan or job_plan == plan_name


def _finished_elapsed(
    root: Path,
    plan_name: str | None,
    task_id: str,
    candidates: list[dict[str, Any]],
) -> int | None:
    """Return a settled ticket's duration, never its age since stopping."""
    if task_id:
        record = _read_task_record(root / ".snodo" / "tasks" / task_id / "state.json")
        # Task records share a directory by ticket id, so a same-named ticket
        # from another plan must not supply either timestamp.
        if record is not None and _record_plan(record) == plan_name:
            elapsed = _elapsed_between(record.get("started_at"), record.get("completed_at"))
            if elapsed is not None:
                return elapsed
    matching = [job for job in candidates if _job_matches_plan(job, plan_name)]
    if not matching:
        return None
    latest = matching[-1]
    return _elapsed_between(latest.get("started_at"), latest.get("completed_at"))


def _ticket_stop_time(
    root: Path,
    plan_name: str | None,
    task_id: str | None,
    status_file: Path | None,
) -> float | None:
    """Stop time kept for a ticket when its job has no completion time."""
    if task_id:
        record_path = root / ".snodo" / "tasks" / task_id / "state.json"
        record = _read_task_record(record_path)
        if record is not None and (plan_name is None or _record_plan(record) == plan_name):
            completed = _timestamp(record.get("completed_at"))
            if completed is not None:
                return completed
            try:
                return record_path.stat().st_mtime
            except OSError:
                pass
    if status_file is not None:
        try:
            return status_file.stat().st_mtime
        except OSError:
            pass
    return None


def _stop_fields(
    job: dict[str, Any] | None,
    now_ts: float,
    *,
    root: Path | None = None,
    plan_name: str | None = None,
    task_id: str | None = None,
    status_file: Path | None = None,
) -> dict[str, Any]:
    state = job if isinstance(job, dict) else {}
    halt = state.get("halt")
    outcome = halt.get("halt_type") if isinstance(halt, dict) else None
    if outcome is None:
        outcome = state.get("halt_type")
    completed = _timestamp(state.get("completed_at"))
    if completed is None and root is not None:
        completed = _ticket_stop_time(root, plan_name, task_id, status_file)
    seconds = max(0, int(now_ts - completed)) if completed is not None else None
    return {"stop_label": stop_label(outcome, seconds), "seconds_since_stop": seconds}


def _now_timestamp(now: datetime | float) -> float:
    if isinstance(now, datetime):
        return (now if now.tzinfo else now.replace(tzinfo=timezone.utc)).timestamp()
    return float(now)


def _review_row(review: review_runs.ReviewRecord, now_ts: float) -> dict[str, Any]:
    row: dict[str, Any] = {"id": str(review.get("id") or "")}
    for key in ("base", "head", "pull_request"):
        value = review.get(key)
        if value is not None:
            row[key] = value
    row["models"] = [
        {
            "model": str(model.get("model") or ""),
            "steps": int(model.get("steps") or 0),
            "answered": bool(model.get("answered")),
        }
        for model in review.get("models") or []
    ]
    started = _timestamp(review.get("started_at"))
    row["elapsed_seconds"] = max(0, int(now_ts - started)) if started is not None else None
    row["ci"] = bool(review.get("ci"))
    return row


def project_now_tree(project_path: str | Path, now: datetime | float) -> dict[str, Any]:
    """Calculate recent plan/wave/task activity without changing project files."""
    root = Path(project_path)
    now_ts = _now_timestamp(now)
    cutoff = now_ts - WINDOW_SECONDS
    empty: dict[str, Any] = {
        "liveness": "no_recent_signal", "last_activity": None, "plans": [], "outside_plan": [], "reviews": []
    }
    try:
        if not root.is_dir() or not (root / ".snodo").is_dir():
            return empty
        provider = DashboardDataProvider(str(root))
        plans = provider.get_plans()
        tasks = provider.get_tasks("")
        jobs = provider.get_jobs("")
        plans_dir = root / ".snodo" / "plans"
        plan_dirs = {path.name: path for path in plans_dir.iterdir() if path.is_dir()} if plans_dir.exists() else {}

        queues_by_plan = _queue_by_plan(root)

        # Preflight the records because the recon reader intentionally skips
        # individual unreadable files. In the tree, unreadable recon storage
        # must leave the established plan/task/job result untouched.
        recon_records: list[dict[str, Any]] = []
        recon_dir = root / ".snodo" / "recons"
        try:
            if recon_dir.exists():
                for run_dir in recon_dir.iterdir():
                    if run_dir.is_dir() and (run_dir / "state.json").exists():
                        (run_dir / "state.json").read_bytes()
                recon_records = project_recon_runs(root, now)
        except OSError:
            recon_records = []

        review_records = project_review_records(root) or []

        try:
            superseded_ids = {str(value) for value in _superseded_ids(_job_rule_rows(root, jobs))}
        except Exception:
            superseded_ids = set()

        jobs_by_ref: dict[str, list[dict[str, Any]]] = {}
        job_signal: dict[str, float] = {}
        for job in jobs:
            ref = str(job.get("task_ref") or "")
            stamps = [_timestamp(job.get(key)) for key in ("created_at", "started_at", "completed_at")]
            stamps = [stamp for stamp in stamps if stamp is not None]
            if ref:
                jobs_by_ref.setdefault(ref, []).append(job)
                if stamps:
                    job_signal[ref] = max(job_signal.get(ref, 0), max(stamps))

        tasks_by_plan: dict[str, list[dict[str, Any]]] = {}
        for task in tasks:
            tasks_by_plan.setdefault(str(task.get("plan_name") or ""), []).append(task)

        recent_plans = []
        project_signals: list[float] = []
        for plan in plans:
            name = str(plan.get("name") or "")
            plan_dir = plan_dirs.get(name)
            status_file = plan_dir / "status.json" if plan_dir else None
            file_stamp = None
            if status_file is not None:
                try:
                    file_stamp = status_file.stat().st_mtime
                except OSError:
                    pass
            owned_tasks = tasks_by_plan.get(name, [])
            task_signal: dict[str, float] = {}
            for task in owned_tasks:
                tid = str(task.get("task_id") or "")
                ref = str(task.get("task_ref") or "")
                value = job_signal.get(tid, job_signal.get(ref))
                if value is not None:
                    task_signal[tid] = value
            last = max([v for v in [file_stamp, *task_signal.values()] if v is not None], default=None)
            if last is None or last < cutoff:
                continue
            project_signals.append(last)
            task_by_id = {str(t.get("task_id")): t for t in owned_tasks}
            waves = []
            for index, wave in enumerate(plan.get("waves") or [], 1):
                wave_tasks = []
                counts: dict[str, int] = {}
                for task_id in wave.get("tasks", []):
                    task_id = str(task_id)
                    task = task_by_id.get(task_id, {"task_id": task_id, "status": plan.get("tasks", {}).get(task_id, "pending")})
                    status = task.get("status", "unknown")
                    counts[status] = counts.get(status, 0) + 1
                    candidates = jobs_by_ref.get(task_id, []) + jobs_by_ref.get(str(task.get("task_ref") or ""), [])
                    unique_candidates: list[dict[str, Any]] = []
                    seen_job_ids: set[str] = set()
                    for candidate in candidates:
                        candidate_id = str(candidate.get("job_id") or candidate.get("id") or "")
                        if candidate_id and candidate_id in seen_job_ids:
                            continue
                        if candidate_id:
                            seen_job_ids.add(candidate_id)
                        unique_candidates.append(candidate)
                    candidates = unique_candidates
                    running = next((job for job in reversed(candidates) if job.get("status") == "running"), None)
                    if running is not None:
                        stamp = _timestamp(running.get("started_at"))
                        elapsed = max(0, int(now_ts - stamp)) if stamp is not None else None
                    else:
                        elapsed = _finished_elapsed(root, name, task_id, candidates)
                    task_row = {
                        "task_id": task_id, "status": status,
                        "job_id": running.get("job_id") if running else None,
                        "elapsed_seconds": elapsed,
                    }
                    if _is_stopped_status(status) and running is None:
                        stopped = [job for job in candidates if _is_stopped_status(job.get("status"))]
                        chosen = stopped[-1] if stopped else (candidates[-1] if candidates else None)
                        task_row.update(_stop_fields(
                            chosen, now_ts,
                            root=root, plan_name=name, task_id=task_id, status_file=status_file,
                        ))
                    wave_tasks.append(task_row)
                waves.append({"number": index, "task_total": len(wave_tasks), "status_counts": counts, "tasks": wave_tasks})
            plan_tasks = plan.get("tasks") or {}
            current_wave = next((i for i, wave in enumerate(plan.get("waves") or [], 1)
                                 if any(plan_tasks.get(str(t), "pending") != "completed" for t in wave.get("tasks", []))),
                                len(waves) if waves else 0)
            row = {"name": name, "current_wave": current_wave, "total_waves": len(waves),
                   "last_activity": last, "waves": waves}
            if queue := queues_by_plan.get(name):
                row["queue_label"] = f"via queue {queue}"
            recent_plans.append(row)

        outside = []
        planned_ids = {str(task.get("task_id") or "") for task in tasks}
        outside_ids = {str(task.get("task_id") or "") for task in tasks_by_plan.get("", [])}
        outside_ids.update(ref for ref in jobs_by_ref if ref and ref not in planned_ids and ":" not in ref)
        for tid in outside_ids:
            candidates = jobs_by_ref.get(tid, [])
            recent = [j for j in candidates if any((s := _timestamp(j.get(k))) is not None and s >= cutoff
                                                   for k in ("created_at", "started_at", "completed_at"))]
            for job in recent:
                project_signals.extend(s for k in ("created_at", "started_at", "completed_at")
                                       if (s := _timestamp(job.get(k))) is not None)
            if not recent:
                continue
            job = next((j for j in reversed(recent) if j.get("status") == "running"), recent[-1])
            if job.get("status") == "running":
                start = _timestamp(job.get("started_at"))
                elapsed = max(0, int(now_ts - start)) if start is not None else None
            else:
                elapsed = _finished_elapsed(root, None, tid, recent)
            row = {"task_id": tid, "status": job.get("status"), "job_id": job.get("job_id"),
                   "elapsed_seconds": elapsed}
            if _is_stopped_status(job.get("status")):
                row.update(_stop_fields(job, now_ts, root=root, task_id=tid))
            if str(job.get("job_id") or job.get("id") or "") in superseded_ids:
                row["superseded"] = True
            outside.append(row)

        recent_plans.sort(key=lambda row: row["last_activity"], reverse=True)
        for review in review_records:
            started = _timestamp(review.get("started_at"))
            ended = _timestamp(review.get("ended_at"))
            if started is not None and started >= cutoff:
                project_signals.append(started)
            if ended is not None and ended >= cutoff:
                project_signals.append(ended)
        review_rows = [
            _review_row(review, now_ts)
            for review in review_records
            if review.get("status") == review_runs.STATUS_RUNNING
        ]
        for recon in recon_records:
            created = _timestamp(recon.get("created_at"))
            completed = _timestamp(recon.get("completed_at"))
            if created is not None and created >= cutoff:
                project_signals.append(created)
            if completed is not None and completed >= cutoff:
                project_signals.append(completed)

        project_last = max(project_signals, default=None)
        working = (any(t.get("status") == "in_progress" for t in tasks)
                   or any(j.get("status") == "running" for j in jobs)
                   or any(recon.get("state") == "running" for recon in recon_records)
                   or any(review.get("status") == review_runs.STATUS_RUNNING for review in review_records))
        liveness = "working" if working else "reporting_not_progressing" if project_last is not None else "no_recent_signal"
        return {"liveness": liveness, "last_activity": project_last, "plans": recent_plans,
                "outside_plan": outside, "reviews": review_rows}
    except Exception:
        return empty
