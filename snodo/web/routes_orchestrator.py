"""Read-only dashboard endpoint for the orchestrator description."""

from __future__ import annotations

from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from snodo.orchestrator_view import orchestrator_view

#: Fixed generic error response; never includes exception or file text.
ERROR_BODY = {"error": "Internal server error"}


def _project(request: Any, name: str) -> Any:
    return next((item for item in request.app.state.projects if item.name == name), None)


async def handler(request: Any) -> JSONResponse:
    """GET endpoint returning the allowlisted orchestrator description."""
    if request.method != "GET":
        return JSONResponse({"error": "Method not allowed"}, status_code=405)
    project_name = request.query_params.get("project")
    if not project_name:
        return JSONResponse({"error": "Missing required query value: project."}, status_code=400)
    project = _project(request, project_name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    try:
        result = await run_in_threadpool(orchestrator_view, project.path)
    except Exception:
        return JSONResponse(ERROR_BODY, status_code=500)
    return JSONResponse(result)
