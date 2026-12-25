"""Build plan rows for the plain dashboard snapshot."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from snodo.infrastructure.plan_branch_delivery import plans_delivery

_CACHE_SECONDS = 15.0
_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}


def _cached(root: Path, key: str, loader, clock) -> dict:
    cache_key = (str(root.resolve()), key)
    now = clock()
    entry = _CACHE.get(cache_key)
    if entry is not None and now - entry[0] < _CACHE_SECONDS:
        return entry[1]
    try:
        value = loader()
        value = value if isinstance(value, dict) else {}
    except Exception:
        value = {}
    _CACHE[cache_key] = (now, value)
    return value


def _queue_map(root: Path) -> dict[str, str | None]:
    snodo = root / ".snodo"
    current: dict[str, set[str]] = {}
    try:
        data = json.loads((snodo / "queues.json").read_text(encoding="utf-8"))
        for queue, names in (data.get("queues") or {}).items():
            for name in names:
                current.setdefault(str(name), set()).add(str(queue))
    except Exception:
        current.clear()
    run_events: dict[str, float] = {}
    files = []
    try:
        files.append(snodo / "audit.log")
        rotations = sorted(snodo.glob("audit.log.*"), key=lambda p: p.name, reverse=True)[:8]
        files.extend(rotations)
    except Exception:
        files = []
    for path in files:
        try:
            lines = path.read_bytes()[-1024 * 1024:].decode("utf-8", "replace").splitlines()
            for line in lines:
                try:
                    event = json.loads(line)
                    data = event.get("data") or {}
                    if event.get("event_type") == "plan_run" and data.get("plan_name"):
                        stamp = event.get("timestamp")
                        if isinstance(stamp, (int, float)):
                            run_events[data["plan_name"]] = max(run_events.get(data["plan_name"], 0), float(stamp))
                        elif stamp:
                            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
                            run_events[data["plan_name"]] = max(run_events.get(data["plan_name"], 0), parsed)
                except Exception:
                    continue
        except Exception:
            continue
    inferred: dict[str, set[str]] = {}
    jobs = snodo / "jobs"
    try:
        for job in jobs.iterdir():
            try:
                task = json.loads((job / "task.json").read_text(encoding="utf-8"))
                if not task.get("queue_run"):
                    continue
                queues = [q.strip() for q in str(task.get("queues") or "").split(",") if q.strip()]
                state = json.loads((job / "state.json").read_text(encoding="utf-8"))
                start = float(state.get("started_at") or 0)
                end = float(state.get("completed_at") or time.time())
                for plan, stamp in run_events.items():
                    if start <= stamp <= end:
                        inferred.setdefault(plan, set()).update(queues)
            except Exception:
                continue
    except Exception:
        inferred.clear()
    names = set(current) | set(inferred)
    return {name: ", ".join(sorted(current.get(name) or inferred.get(name))) if current.get(name) or inferred.get(name) else None for name in names}


def build_plan_rows(root: str | Path, plans: list[dict], clock=time.monotonic) -> list[dict]:
    """Build enriched rows; failures in individual facts are isolated."""
    root = Path(root)
    delivery = _cached(root, "delivery", lambda: plans_delivery(root), clock)
    queues = _cached(root, "queues", lambda: _queue_map(root), clock)
    rows = []
    for plan in plans:
        name = plan.get("name", "")
        tasks = plan.get("tasks") or {}
        try:
            status_path = root / ".snodo" / "plans" / name / "status.json"
            updated = datetime.fromtimestamp(status_path.stat().st_mtime, timezone.utc).isoformat()
        except Exception:
            updated = None
        rows.append({
            "name": name, "intent": plan.get("intent", ""),
            "tasks_total": len(tasks),
            "tasks_completed": sum(s == "completed" for s in tasks.values()),
            "running": any(s in {"in_progress", "running"} for s in tasks.values()),
            "delivery": delivery.get(name), "updated_at": updated,
            "tasks": tasks, "waves": plan.get("waves") or [], "queue": queues.get(name),
        })
    return rows
