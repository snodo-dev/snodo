"""Read-only aggregate model usage statistics across dashboard projects."""

from __future__ import annotations

from importlib import import_module
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from snodo.web.project_choice import chosen_projects



def model_stats(project_path: Any, window_days: int) -> dict[str, Any]:
    """Load the dashboard stats builder only when the Stats view is requested."""
    return import_module("snodo.dashboard.snapshot_stats").model_stats(project_path, window_days)


def merge_model_stats(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """Load and call the dashboard stats merger without a layer import edge."""
    return import_module("snodo.dashboard.snapshot_stats").merge_model_stats(parts)


async def handler(request: Any) -> JSONResponse:
    """Return bounded model statistics for each project and their merged total."""
    if request.method != "GET":
        return JSONResponse({"error": "Method not allowed"}, status_code=405)
    days = request.query_params.get("days", "7")
    if days not in {"7", "30", "90"}:
        return JSONResponse({"error": "days must be 7, 30 or 90"}, status_code=400)
    window_days = int(days)
    projects = chosen_projects(request)
    if projects is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)

    def collect(projects: list[Any]) -> dict[str, Any]:
        rows = [
            {"name": project.name, "stats": model_stats(project.path, window_days)}
            for project in projects
        ]
        return {
            "window_days": window_days,
            "projects": rows,
            "totals": merge_model_stats([row["stats"] for row in rows]),
        }

    result = await run_in_threadpool(collect, projects)
    return JSONResponse(result)
