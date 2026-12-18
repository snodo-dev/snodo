"""Read-only dashboard endpoint for the allowlisted user configuration."""

from __future__ import annotations

from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from snodo.config_view import get_config_view

#: Fixed generic error response; never includes exception or file text.
ERROR_BODY = {"error": "Internal server error"}


async def handler(request: Any) -> JSONResponse:
    """GET endpoint returning the allowlisted configuration projection."""
    if request.method != "GET":
        return JSONResponse({"error": "Method not allowed"}, status_code=405)
    try:
        result = await run_in_threadpool(get_config_view)
    except Exception:
        return JSONResponse(ERROR_BODY, status_code=500)
    return JSONResponse(result)
