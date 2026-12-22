"""Read-only endpoint for evidence from an individual plan stage."""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from snodo.web.plan_stage import build_stage_detail
from snodo.web.task_spec import _safe_name


async def handler(request: Request) -> JSONResponse:
    """Return stage evidence selected by registered project and plan name."""
    project_name = request.query_params.get("project")
    plan_name = request.query_params.get("plan")
    kind = request.query_params.get("kind")
    ref = request.query_params.get("ref")
    agent = request.query_params.get("agent") or None
    if not project_name or not plan_name or not ref:
        return JSONResponse({"error": "Project, plan and ref are required."}, status_code=400)
    if not _safe_name(plan_name):
        return JSONResponse({"error": "Invalid plan name."}, status_code=400)
    if kind not in {"plan", "wave", "task", "agent"}:
        return JSONResponse({"error": "Invalid stage kind."}, status_code=400)
    if kind == "agent" and not agent:
        return JSONResponse({"error": "Agent is required."}, status_code=400)

    project = next(
        (item for item in request.app.state.projects if item.name == project_name),
        None,
    )
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)

    detail = await run_in_threadpool(build_stage_detail, project.path, plan_name, kind, ref, agent)
    if detail is None:
        return JSONResponse({"error": "Stage not found."}, status_code=404)
    return JSONResponse(detail)
