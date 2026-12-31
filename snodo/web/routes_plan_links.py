"""Read-only endpoint for a plan's cross-project links."""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from snodo.web.plan_links_downstream import downstream_links
from snodo.web.plan_links_upstream import upstream_links
from snodo.web.project_choice import find_project
from snodo.web.task_spec import _safe_name


async def handler(request: Request) -> JSONResponse:
    """Return links selected by registered project and safe plan name."""
    project_name = request.query_params.get("project")
    plan_name = request.query_params.get("plan")
    if not project_name or not plan_name:
        return JSONResponse({"error": "Project and plan are required."}, status_code=400)
    if not _safe_name(plan_name):
        return JSONResponse({"error": "Invalid plan name."}, status_code=400)

    projects = request.app.state.projects
    project = find_project(request, project_name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)

    upstream = await run_in_threadpool(upstream_links, projects, project.path, plan_name)
    downstream = await run_in_threadpool(downstream_links, projects, project.path, plan_name)
    return JSONResponse({"upstream": upstream, "downstream": downstream})
