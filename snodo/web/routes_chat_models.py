"""Read-only dashboard route for the configured chat model choices.

The page token travels in the ``X-Snodo-Page-Token`` request header and is
checked by the helper in :mod:`snodo.web.routes_chat`.  The configuration is
read per request in a worker thread, and error bodies are fixed mappings that
never include exception text, paths or credentials.
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from snodo.web.chat_models import get_chat_models
from snodo.web.routes_chat import TOKEN_ERROR_BODY, _authorized

#: Fixed dashboard route path for the chat model choices.
MODELS_PATH = "/api/chat/models"

ERROR_BODY = {"error": "Internal server error"}
METHOD_NOT_ALLOWED_BODY = {"error": "Method not allowed"}


def _error(body: dict[str, str], status_code: int) -> JSONResponse:
    return JSONResponse(dict(body), status_code=status_code)


async def models_handler(request: Request) -> JSONResponse:
    """GET endpoint returning the configured opencode-cli chat model choices."""
    if request.method != "GET":
        return _error(METHOD_NOT_ALLOWED_BODY, 405)
    if not _authorized(request):
        return _error(TOKEN_ERROR_BODY, 403)
    try:
        result = await run_in_threadpool(get_chat_models)
    except Exception:
        return _error(ERROR_BODY, 500)
    return JSONResponse(result)


def chat_model_routes() -> list[Route]:
    """Return the dashboard chat model routes for the application to register."""
    return [Route(MODELS_PATH, models_handler, methods=["GET"])]


#: Alternative names for callers pairing this factory with other route modules.
chat_models_routes = chat_model_routes
routes = chat_model_routes
handler = models_handler

__all__ = [
    "MODELS_PATH",
    "ERROR_BODY",
    "METHOD_NOT_ALLOWED_BODY",
    "models_handler",
    "handler",
    "chat_model_routes",
    "chat_models_routes",
    "routes",
]
