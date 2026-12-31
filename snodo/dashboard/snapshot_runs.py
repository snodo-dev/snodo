"""Plain-data snapshot builders for in-flight plans, waiting, and outcomes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import NotRequired, TypedDict

from snodo.dashboard.stop_words import (
    BEING_SORTED_OUT,
    NEEDS_YOU,
    NOT_PICKED_UP,
    stop_label,
)
from snodo.infrastructure.validator_progress import (
    ValidatorProgress,
    _FINISHED as _FINISHED,
    _SELECTED as _SELECTED,
    _STARTED as _STARTED,
    parse_validator_progress,
)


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


class WaitingRequest(TypedDict):
    kind: str
    request_id: str
    label: str
    asked_by: str
    text: str
    waited_seconds: float | None
    command: NotRequired[str]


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
    waiting: list[WaitingTask | WaitingRequest]
    outcomes: list[Outcome]


#: Optional reader/store substitutions; resolved at read time when unset.
open_requests = None
SessionManager = None


def open_request_rows(snapshot: dict, now: float | None = None) -> list[WaitingRequest]:
    """Read a project's open operator requests as waiting-strip rows.

    Rows are plain data. A failed read yields no request rows so the rest of
    the dashboard stays as it was; malformed entries are skipped one by one.
    """
    if not isinstance(snapshot, dict):
        return []
    if now is None:
        now = _number(snapshot.get("now"))
    if isinstance(snapshot.get("requests"), list):
        raw = snapshot["requests"]
    else:
        project_root = snapshot.get("project_root")
        if not isinstance(project_root, str) or not project_root:
            return []
        try:
            from snodo.infrastructure import operator_requests, session
            moment = (
                datetime.fromtimestamp(now, UTC) if now is not None else None
            )
            reader = (
                open_requests if open_requests is not None
                else operator_requests.open_requests
            )
            manager = (
                SessionManager if SessionManager is not None
                else session.SessionManager
            )
            raw = reader(manager(), project_root, now=moment)
        except Exception:
            return []
    if not isinstance(raw, list):
        return []
    rows: list[WaitingRequest] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if not isinstance(text, str) or not text:
            continue
        asked_by = item.get("asked_by")
        asked_by = asked_by if isinstance(asked_by, str) else ""
        asked_at = _timestamp(item.get("asked_at"))
        if now is not None and asked_at is not None:
            waited = max(0.0, now - asked_at)
        else:
            waited = _number(item.get("waited_seconds"))
        row: WaitingRequest = {
            "kind": "request",
            "request_id": str(item.get("request_id") or item.get("id") or ""),
            "label": NEEDS_YOU,
            "asked_by": asked_by,
            "text": text,
            "waited_seconds": waited,
        }
        command = item.get("command")
        if isinstance(command, str) and command:
            row["command"] = command
        rows.append(row)
    return rows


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

    waiting: list[WaitingTask | WaitingRequest] = list(
        open_request_rows(liveness, now)
    )
    for item in (liveness.get("attention") or {}).get("awaiting", []) or []:
        waited = _number(item.get("waited_seconds"))
        label = item.get("label")
        if not isinstance(label, str) or not label:
            outcome = item.get("outcome") or item.get("event_type") or item.get("awaits")
            label = stop_label(str(outcome) if outcome is not None else None, waited)
        waiting.append({
            "task_id": str(item.get("task_ref") or ""),
            "label": str(label),
            "waited_seconds": waited,
        })
    waiting.sort(key=lambda row: (
        0 if row.get("kind") == "request" else 1,
        _waiting_order(row["label"]),
    ))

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


def _waiting_order(label: str) -> int:
    return {
        NEEDS_YOU: 0,
        NOT_PICKED_UP: 1,
        BEING_SORTED_OUT: 2,
    }.get(label, 3)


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
