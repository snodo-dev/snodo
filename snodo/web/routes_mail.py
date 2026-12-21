"""Read-only dashboard mail endpoint."""

from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from snodo.web.mail import NOTICE, build_mail


async def handler(request: Any) -> JSONResponse:
    """Return the mail picture without modifying the underlying stores."""
    try:
        result = await run_in_threadpool(build_mail, request.app.state.projects)
    except Exception:
        result = {"notice": NOTICE, "orchestrators": [], "threads": []}
    return JSONResponse(result)
