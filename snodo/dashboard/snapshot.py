"""Assemble the dashboard's versioned, JSON-friendly project snapshot."""

from datetime import datetime, timezone
from pathlib import Path

from snodo.cli.json_output import schema_name
from snodo.dashboard import snapshot_history, snapshot_metrics, snapshot_runs, snapshot_tiles
from snodo.dashboard.providers import DashboardDataProvider


def build_snapshot(project_root: str | Path, provider=None) -> dict:
    """Build one serializable view of the current project state."""
    root = Path(project_root)
    provider = provider or DashboardDataProvider(str(root))
    result = {
        "schema": schema_name("dashboard"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": getattr(provider, "project_name", root.name),
        "header": None, "tiles": None, "in_flight": None,
        "waiting": None, "outcomes": None, "plans": None,
        "history": None, "notes": [],
    }
    plans = _section(result, "plans", provider.get_plans)
    liveness = _section(result, "liveness", provider.get_liveness_snapshot)
    if plans is not None and liveness is not None:
        result["header"] = _section(
            result, "header", lambda: snapshot_tiles.header_state(liveness))
        metrics = _section(result, "tile_metrics", lambda: snapshot_metrics.snapshot_metrics(root))
        result["tiles"] = _section(
            result, "tiles", lambda: snapshot_tiles.metric_tiles(liveness, plans, metrics))
        jobs = _section(result, "jobs", lambda: provider.get_jobs(""))
        if jobs is not None:
            run_data = _section(result, "runs", lambda: snapshot_runs.build_run_snapshot(
                liveness, plans, jobs, {}, datetime.now(timezone.utc).timestamp()))
            if run_data is not None:
                result["in_flight"] = run_data["in_flight"]
                result["waiting"] = run_data["waiting"]
                result["outcomes"] = run_data["outcomes"]
        result["plans"] = [{
            "name": plan.get("name", ""), "intent": plan.get("intent", ""),
            "tasks_total": len(plan.get("tasks") or {}),
            "tasks_completed": sum(s == "completed" for s in (plan.get("tasks") or {}).values()),
            "running": any(s in {"in_progress", "running"} for s in (plan.get("tasks") or {}).values()),
            "delivery": None, "updated_at": None,
        } for plan in plans]
        if plans:
            result["notes"].append("Plan delivery and updated time are unavailable.")
    history = {}
    for key, builder in (
        ("delivery", lambda: snapshot_history.delivery_summary(root, 30)),
        ("gates", lambda: snapshot_history.gates_summary(root, 30)),
    ):
        history[key] = _section(result, key, builder)
    result["history"] = history
    return result


def _section(result: dict, name: str, builder, fallback=None):
    try:
        return builder()
    except Exception as exc:
        result["notes"].append(f"{name} section failed: {type(exc).__name__}")
        return fallback
