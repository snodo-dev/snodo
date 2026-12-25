"""Read-only endpoint for an individual plan's details."""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from snodo.web.plan_detail_view import build_plan_detail
from snodo.web.task_spec import _safe_name


async def handler(request: Request) -> JSONResponse:
    """Return plan details selected by registered project and plan name."""
    project_name = request.query_params.get("project")
    plan_name = request.query_params.get("plan")
    if not project_name or not plan_name:
        return JSONResponse({"error": "Project and plan are required."}, status_code=400)
    if not _safe_name(plan_name):
        return JSONResponse({"error": "Invalid plan name."}, status_code=400)

    project = next(
        (item for item in request.app.state.projects if item.name == project_name),
        None,
    )
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)

    detail = await run_in_threadpool(build_plan_detail, project.path, plan_name)
    if detail is None:
        return JSONResponse({"error": "Plan not found."}, status_code=404)
    return JSONResponse(detail)
