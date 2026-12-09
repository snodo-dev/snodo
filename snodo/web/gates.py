"""Read-only gate send-back records for web dashboards.

A send-back is a blocked halt recorded in task state or an archived attempt.
Its timestamp and stopping validator come from that record; resolution is
derived from live and archived plan status plus current task state.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from snodo.web.flow import blocked_attempts


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
        except ValueError:
            return None
    return None


def _stopping_validator(state: dict[str, Any]) -> str | None:
    halt = state.get("halt")
    if not isinstance(halt, dict):
        return None
    results = halt.get("validator_results")
    if not isinstance(results, list):
        return None
    for result in results:
        if isinstance(result, dict) and result.get("severity") == "blocker":
            validator_id = result.get("validator_id")
            if isinstance(validator_id, str) and validator_id:
                return validator_id
    return None


def _plan_tasks(snodo: Path) -> dict[str, list[tuple[str, str, str | None, bool]]]:
    """Read each plan once. Prefer recorded plan, then live, then newest archive."""
    found: dict[str, list[tuple[str, str, str | None, bool]]] = {}
    for base, live in ((snodo / "plans", True), (snodo / "plans-archive", False)):
        try:
            plans = list(path for path in base.iterdir() if path.is_dir())
        except OSError:
            continue
        def newest(path: Path) -> tuple[int, str]:
            try:
                modified = path.stat().st_mtime_ns
            except OSError:
                modified = 0
            return modified, path.name
        plans.sort(key=newest, reverse=True)
        for directory in plans:
            data = _read_json(directory / "status.json")
            tasks = data.get("tasks")
            if not isinstance(tasks, dict):
                continue
            for task_id, value in tasks.items():
                if not isinstance(task_id, str):
                    continue
                if isinstance(value, dict):
                    status, parent = value.get("status"), value.get("parent_task_ref")
                else:
                    status, parent = value, None
                if isinstance(status, str):
                    found.setdefault(task_id, []).append((directory.name, status, parent if isinstance(parent, str) else None, live))
    return found


def gate_records(project_path: str | Path, window_days: int, now: datetime | None = None) -> list[dict[str, Any]]:
    """Return one row for each plan task with a send-back in the time window."""
    root = Path(project_path)
    snodo = root / ".snodo"
    if not snodo.is_dir():
        return []

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    cutoff = current.timestamp() - max(0, window_days) * 86400
    tasks_dir = snodo / "tasks"
    tasks_by_id = _plan_tasks(snodo)
    children_by_parent: dict[str, bool] = {}
    try:
        for child in (path for path in tasks_dir.iterdir() if path.is_dir()):
            child_state = _read_json(child / "state.json")
            parent = child_state.get("parent_task_ref")
            if isinstance(parent, str) and child_state.get("status") == "completed":
                children_by_parent[parent] = True
    except OSError:
        pass

    if not tasks_dir.is_dir():
        return []
    grouped: dict[tuple[str | None, str], list[tuple[datetime, str | None, dict[str, Any]]]] = {}
    try:
        task_dirs = sorted(path for path in tasks_dir.iterdir() if path.is_dir())
    except OSError:
        return []
    for task_dir in task_dirs:
        task_id = task_dir.name
        if "_fix_" in task_id:
            continue
        for state in blocked_attempts(task_dir):
            stamp = _timestamp(state.get("completed_at"))
            if stamp is None or stamp.timestamp() < cutoff or stamp > current:
                continue
            plan = state.get("plan_name")
            if not isinstance(plan, str) or not plan:
                plan = None
            key = (plan, task_id)
            grouped.setdefault(key, []).append((stamp, _stopping_validator(state), state))

    records = []
    for (plan, task), sends in grouped.items():
        stamp, validator, _send_state = max(sends, key=lambda item: item[0])
        candidates = tasks_by_id.get(task, [])
        match = next((item for item in candidates if item[0] == plan), None) if plan else None
        if match is None and candidates:
            match = next((item for item in candidates if item[3]), candidates[0])
        resolved_plan = plan or (match[0] if match else None)
        task_state = _read_json(tasks_dir / task / "state.json")
        landed = task_state.get("status") == "completed" or (match is not None and match[1] == "completed")
        landed = landed or children_by_parent.get(task, False)
        resolution = ("landed_after_retry" if landed else "obsolete" if match is None or not match[3]
                      else "needs_action" if match[1] in {"blocked", "errored", "failed", "unmerged"}
                      else "pending")
        records.append({
            "task": task,
            "plan": resolved_plan,
            "validator": validator,
            "outcome": "landed_after_retry" if landed else "not_landed",
            "resolution": resolution,
            "when": stamp.isoformat(),
        })
    return sorted(records, key=lambda record: (record["when"], record["plan"] or "", record["task"]))


def summarize_gates(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate gate rows by validator; missing IDs display as ``unknown``."""
    counts: dict[str, int] = {}
    for record in records:
        validator = record.get("validator") or "unknown"
        counts[validator] = counts.get(validator, 0) + 1
    return {
        "sent_back": len(records),
        "landed_after_retry": sum(record.get("outcome") == "landed_after_retry" for record in records),
        "needs_action": sum(record.get("resolution") == "needs_action" for record in records),
        "by_validator": [
            {"validator": validator, "count": count}
            for validator, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ],
    }
