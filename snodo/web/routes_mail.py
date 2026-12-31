"""Read-only dashboard mail endpoint."""

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from snodo.web.mail import NOTICE, build_mail
from snodo.web.project_choice import chosen_projects


async def handler(request: Request) -> JSONResponse:
    """Return the mail picture without modifying the underlying stores."""
    projects = chosen_projects(request)
    if projects is None:
        return JSONResponse({"error": "Unknown project."}, status_code=404)
    try:
        if request.query_params.get("project") is None:
            result = await run_in_threadpool(build_mail, projects)
        else:
            result = await run_in_threadpool(
                build_mail, request.app.state.projects, projects[0]
            )
    except Exception:
        result = {"notice": NOTICE, "orchestrators": [], "threads": []}
    return JSONResponse(result)
