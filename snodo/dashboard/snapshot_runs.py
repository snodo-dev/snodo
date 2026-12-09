"""Plain-data snapshot builders for in-flight plans, waiting, and outcomes."""

from __future__ import annotations

import re
from datetime import datetime
from typing import TypedDict


class ValidatorProgress(TypedDict):
    validator_id: str
    model: str | None
    decided_by: str | None
    probability: float | None
    runner_up: str | None
    state: str


class TaskProgress(TypedDict):
    id: str
    wave: int | None
    status: str
    phase: str | None
    elapsed_seconds: float | None
    note: str | None
    validators: list[ValidatorProgress]


class TaskSegment(TypedDict):
    status: str


class InFlightPlan(TypedDict):
    name: str
    queue: str | None
    elapsed_seconds: float | None
    segments: list[TaskSegment]
    tasks: list[TaskProgress]


class WaitingTask(TypedDict):
    task_id: str
    label: str
    waited_seconds: float | None


class Outcome(TypedDict):
    time: float | None
    task_id: str
    plan: str | None
    outcome: str
    validator: str | None
    duration_seconds: float | None
    cost: float | None


class RunSnapshot(TypedDict):
    in_flight: list[InFlightPlan]
    waiting: list[WaitingTask]
    outcomes: list[Outcome]


_SELECTED = re.compile(
    r"^\s+(?P<id>[^:]+): model selected (?P<model>\S+) "
    r"\(decided_by=(?P<decided_by>[^,)]*)"
    r"(?:, p=(?P<probability>[0-9]+(?:\.[0-9]+)?))?"
    r"(?:, runner_up=(?P<runner_up>[^ ]+) \(p=[0-9]+(?:\.[0-9]+)?\))?\)$"
)
_STARTED = re.compile(r"^\s+(?P<id>[^:]+): started(?: \(model (?P<model>[^)]+)\))?$")
_FINISHED = re.compile(r"^\s+(?P<id>[^:]+): finished$")


def build_run_snapshot(
    liveness: dict,
    plans: list[dict],
    jobs: list[dict],
    log_tails: dict[str, str],
    now: float,
) -> RunSnapshot:
    """Build JSON-friendly run rows from already collected dashboard data."""
    runs = liveness.get("runs_all", liveness.get("runs", [])) or []
    runs_by_task = {
        _value(run, "run_id"): run for run in runs
        if _value(run, "kind") == "task"
    }
    jobs_by_task: dict[str, dict] = {}
    for job in jobs:
        ref = str(job.get("task_ref") or "")
        if ref:
            jobs_by_task[ref] = job

    queue_by_plan: dict[str, str] = {}
    for event in liveness.get("tail_events", []) or []:
        if event.get("event_type") != "plan_run":
            continue
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        name = data.get("plan_name") or data.get("name")
        if name:
            if data.get("trigger") == "queue" and data.get("queue"):
                queue_by_plan[str(name)] = str(data["queue"])
            else:
                queue_by_plan.pop(str(name), None)

    in_flight: list[InFlightPlan] = []
    task_plan: dict[str, str] = {}
    for plan in plans:
        name = str(plan.get("name") or "")
        task_map = plan.get("tasks") or {}
        wave_by_task: dict[str, int] = {}
        ordered: list[str] = []
        for index, wave in enumerate(plan.get("waves") or [], 1):
            for task_id in wave.get("tasks") or []:
                task_id = str(task_id)
                wave_by_task[task_id] = index
                if task_id not in ordered:
                    ordered.append(task_id)
        ordered.extend(str(task_id) for task_id in task_map if str(task_id) not in ordered)
        statuses = {task_id: str(task_map.get(task_id, "pending")) for task_id in ordered}
        for task_id in ordered:
            task_plan[task_id] = name
        running_now = any(status in {"in_progress", "running"} for status in statuses.values())
        activity_stamps: list[float] = []
        for task_id in ordered:
            run = runs_by_task.get(task_id)
            job = jobs_by_task.get(task_id) or jobs_by_task.get(f"{name}:{task_id}")
            for value in (
                _value(run, "started_at") if run else None,
                _value(run, "completed_at") if run else None,
                _call(run, "last_moved") if run else None,
                (job or {}).get("started_at"), (job or {}).get("completed_at"),
            ):
                stamp = _timestamp(value)
                if stamp is not None:
                    activity_stamps.append(stamp)
        updated = _timestamp(plan.get("updated_at"))
        if updated is not None:
            activity_stamps.append(updated)
        last_activity = max(activity_stamps, default=None)
        if not running_now and (last_activity is None or now - last_activity > 24 * 60 * 60):
            continue

        task_rows: list[TaskProgress] = []
        stamps: list[float] = []
        for task_id in ordered:
            status = statuses[task_id]
            run = runs_by_task.get(task_id)
            job = jobs_by_task.get(task_id) or jobs_by_task.get(f"{name}:{task_id}")
            start = _number(_value(run, "started_at")) if run else _number((job or {}).get("started_at"))
            if start is not None:
                stamps.append(start)
            tail = log_tails.get(str((job or {}).get("job_id") or ""), "")
            validators = parse_validator_progress(tail)
            task_rows.append({
                "id": task_id, "wave": wave_by_task.get(task_id), "status": status,
                "phase": _phase(run),
                "elapsed_seconds": max(0.0, now - start) if start is not None else None,
                "note": _value(run, "description") or None,
                "validators": validators,
            })
        in_flight.append({
            "name": name, "queue": queue_by_plan.get(name),
            "elapsed_seconds": max(0.0, now - min(stamps)) if stamps else None,
            "segments": [{"status": statuses[task_id]} for task_id in ordered],
            "tasks": task_rows,
            "_last_activity": last_activity if last_activity is not None else float("-inf"),
        })
    in_flight.sort(key=lambda row: (-row["_last_activity"], row["name"]))
    for row in in_flight:
        del row["_last_activity"]

    waiting = []
    for item in (liveness.get("attention") or {}).get("awaiting", []) or []:
        waiting.append({
            "task_id": str(item.get("task_ref") or ""),
            "label": str(item.get("awaits") or item.get("outcome") or ""),
            "waited_seconds": _number(item.get("waited_seconds")),
        })

    outcomes: list[Outcome] = []
    for run in runs:
        if _value(run, "kind") != "task" or not _terminal(_value(run, "status")):
            continue
        task_id = str(_value(run, "run_id") or "")
        duration = _call(run, "duration_seconds", now)
        last = _value(run, "completed_at")
        if last is None:
            last = _call(run, "last_moved")
        if last is None:
            last = _value(run, "started_at")
        outcomes.append({
            "time": _number(last), "task_id": task_id,
            "plan": task_plan.get(task_id), "outcome": str(_value(run, "status") or ""),
            "validator": _stopping_validator(run),
            "duration_seconds": _number(duration),
            "cost": _number(_value(run, "cost_total")),
        })
    outcomes.sort(key=lambda row: row["time"] if row["time"] is not None else float("-inf"), reverse=True)
    return {"in_flight": in_flight, "waiting": waiting, "outcomes": outcomes[:20]}


def parse_validator_progress(log_tail: str) -> list[ValidatorProgress]:
    """Parse the runner's exact progress lines; absent details remain None."""
    parsed: dict[str, ValidatorProgress] = {}
    for line in log_tail.splitlines():
        match = _SELECTED.fullmatch(line)
        if match:
            validator_id = match.group("id")
            entry = parsed.setdefault(validator_id, _validator(validator_id))
            entry.update({
                "model": match.group("model"), "decided_by": match.group("decided_by") or None,
                "probability": _float(match.group("probability")),
                "runner_up": match.group("runner_up"), "state": "selecting",
            })
            continue
        match = _STARTED.fullmatch(line)
        if match:
            validator_id = match.group("id")
            entry = parsed.setdefault(validator_id, _validator(validator_id))
            entry["model"] = match.group("model") or entry["model"]
            if entry["state"] != "done":
                entry["state"] = "running"
            continue
        match = _FINISHED.fullmatch(line)
        if match:
            validator_id = match.group("id")
            entry = parsed.setdefault(validator_id, _validator(validator_id))
            entry["state"] = "done"
    return list(parsed.values())


def _validator(validator_id: str) -> ValidatorProgress:
    return {"validator_id": validator_id, "model": None, "decided_by": None,
            "probability": None, "runner_up": None, "state": "selecting"}


def _value(record: object, key: str):
    return record.get(key) if isinstance(record, dict) else getattr(record, key, None)


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


def _timestamp(value: object) -> float | None:
    number = _number(value)
    if number is not None:
        return number
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _phase(run: object) -> str | None:
    if run is None:
        return None
    method = getattr(run, "phase_group", None)
    if callable(method):
        try:
            return method(0)[0]
        except (TypeError, ValueError):
            return None
    return _value(run, "phase")


def _call(run: object, name: str, *args):
    method = getattr(run, name, None)
    if callable(method):
        try:
            return method(*args)
        except (TypeError, ValueError):
            return None
    return _value(run, name)


def _terminal(status: object) -> bool:
    return status in {"completed", "failed", "cancelled", "unmerged", "blocked"}


def _stopping_validator(run: object) -> str | None:
    value = _value(run, "validator_id") or _value(run, "stopping_validator")
    return str(value) if value else None
