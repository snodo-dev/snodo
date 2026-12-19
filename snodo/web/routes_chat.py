"""Dashboard chat routes: status, start, stop and guarded forwarding.

The process manager is read from ``request.app.state.chat_manager``; importing
this module creates no manager and starts no process.  Every route except the
status read requires the per-process page token in the
``X-Snodo-Page-Token`` request header, compared in constant time.  Error bodies
are fixed mappings and never include paths, exception text, the executable
path or credentials.
"""

from __future__ import annotations

import hmac
import json
import re
from typing import TYPE_CHECKING, Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from snodo.web.chat_opencode import detect_chat_opencode
from snodo.web.chat_proxy import ERROR_BODY as PROXY_ERROR_BODY
from snodo.web.chat_proxy import forward_request

if TYPE_CHECKING:
    from snodo.web.chat_process import ChatProcessManager

#: Documented application-state attribute holding the chat process manager.
MANAGER_STATE_ATTRIBUTE = "chat_manager"

#: Request header carrying the per-process dashboard page token.
PAGE_TOKEN_HEADER = "X-Snodo-Page-Token"  # noqa: S105 - header name, not a secret
TOKEN_HEADER = PAGE_TOKEN_HEADER
_TOKEN_HEADERS = (PAGE_TOKEN_HEADER, "X-Page-Token", "X-Snodo-Token")

#: Fixed dashboard route paths.
STATUS_PATH = "/api/chat/status"
START_PATH = "/api/chat/start"
STOP_PATH = "/api/chat/stop"
FORWARD_PREFIX = "/api/chat/oc/"
_FORWARD_BASE = "/api/chat/oc"

#: Longest accepted model name.
MODEL_NAME_MAX_LENGTH = 128
_MODEL_NAME_PATTERN = re.compile(r"[A-Za-z0-9._\-:/]+")
_OPENCODE_KEYS = ("found", "version", "major", "supported", "message")

ERROR_BODY = {"error": "Internal server error"}
METHOD_NOT_ALLOWED_BODY = {"error": "Method not allowed"}
TOKEN_ERROR_BODY = {"error": "Invalid page token."}
INVALID_JSON_BODY = {"error": "Invalid JSON body."}
PROJECT_REQUIRED_BODY = {"error": "Request requires project."}
PROJECT_NOT_FOUND_BODY = {"error": "Project not found."}
INVALID_MODEL_BODY = {"error": "Invalid model name."}
START_ERROR_BODY = {"error": "Could not start the chat server."}


def _error(body: dict[str, str], status_code: int) -> JSONResponse:
    return JSONResponse(dict(body), status_code=status_code)


def _constant_time_text_equal(left: str, right: str) -> bool:
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def _authorized(request: Request) -> bool:
    expected = getattr(request.app.state, "page_token", None)
    if not isinstance(expected, str) or not expected:
        return False
    for header in _TOKEN_HEADERS:
        token = request.headers.get(header)
        if token is not None:
            return bool(token) and _constant_time_text_equal(token, expected)
    return False


def _project(request: Request, name: str) -> Any:
    return next((item for item in request.app.state.projects if item.name == name), None)


def _manager(request: Request) -> ChatProcessManager:
    return getattr(request.app.state, MANAGER_STATE_ATTRIBUTE)


def _valid_model(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MODEL_NAME_MAX_LENGTH
        and _MODEL_NAME_PATTERN.fullmatch(value) is not None
    )


def _clean_server(value: Any) -> dict[str, object]:
    """Keep only the dashboard-safe status fields from a manager mapping."""
    if not isinstance(value, dict):
        return {"running": False, "project": None, "version": None}
    project = value.get("project")
    version = value.get("version")
    return {
        "running": value.get("running") is True,
        "project": project if isinstance(project, str) else None,
        "version": version if isinstance(version, str) else None,
    }


def _opencode_mapping(discovery: Any) -> dict[str, object]:
    """Return only the dashboard-safe opencode fields."""
    mapping = None
    for attribute in ("to_mapping", "dashboard_safe", "to_dict"):
        method = getattr(discovery, attribute, None)
        if callable(method):
            mapping = method()
            break
    if mapping is None and isinstance(discovery, dict):
        mapping = discovery
    if not isinstance(mapping, dict):
        raise ValueError("opencode status is not a mapping")
    return {key: mapping.get(key) for key in _OPENCODE_KEYS}


def _upstream_path(request: Request) -> str:
    raw_path = request.scope.get("raw_path")
    if isinstance(raw_path, (bytes, bytearray)):
        path = bytes(raw_path).decode("latin-1")
    else:
        path = request.url.path
    if path.startswith(_FORWARD_BASE):
        remainder = path[len(_FORWARD_BASE):]
        return remainder if remainder.startswith("/") else "/" + remainder
    return path or "/"


async def status_handler(request: Request) -> JSONResponse:
    """GET endpoint reporting opencode support, server state and page token."""
    if request.method not in {"GET", "HEAD"}:
        return _error(METHOD_NOT_ALLOWED_BODY, 405)
    try:
        discovery = await run_in_threadpool(detect_chat_opencode)
        opencode = _opencode_mapping(discovery)
        manager = _manager(request)
        server = _clean_server(await run_in_threadpool(manager.status))
        return JSONResponse(
            {
                "opencode": opencode,
                "running": server["running"],
                "project": server["project"],
                "page_token": request.app.state.page_token,
            }
        )
    except Exception:
        return _error(ERROR_BODY, 500)


async def start_handler(request: Request) -> JSONResponse:
    """POST endpoint starting the private chat server for one project."""
    if request.method != "POST":
        return _error(METHOD_NOT_ALLOWED_BODY, 405)
    if not _authorized(request):
        return _error(TOKEN_ERROR_BODY, 403)
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error(INVALID_JSON_BODY, 400)
    if not isinstance(payload, dict):
        return _error(INVALID_JSON_BODY, 400)
    name = payload.get("project")
    if not isinstance(name, str) or not name:
        return _error(PROJECT_REQUIRED_BODY, 400)
    model_value = payload.get("model")
    if model_value is None or model_value == "":
        model = None
    elif _valid_model(model_value):
        model = model_value
    else:
        return _error(INVALID_MODEL_BODY, 400)
    project = _project(request, name)
    if project is None:
        return _error(PROJECT_NOT_FOUND_BODY, 404)
    try:
        manager = _manager(request)
        result = await run_in_threadpool(manager.start, project.name, project.path, model)
        if result is None:
            result = await run_in_threadpool(manager.status)
    except Exception:
        return _error(ERROR_BODY, 500)
    if isinstance(result, dict) and "error" in result:
        return _error(START_ERROR_BODY, 400)
    if not isinstance(result, dict):
        return _error(ERROR_BODY, 500)
    return JSONResponse(_clean_server(result))


async def stop_handler(request: Request) -> JSONResponse:
    """POST endpoint stopping any running chat server."""
    if request.method != "POST":
        return _error(METHOD_NOT_ALLOWED_BODY, 405)
    if not _authorized(request):
        return _error(TOKEN_ERROR_BODY, 403)
    try:
        manager = _manager(request)
        await run_in_threadpool(manager.stop)
        state = await run_in_threadpool(manager.status)
    except Exception:
        return _error(ERROR_BODY, 500)
    return JSONResponse(_clean_server(state))


async def forward_handler(request: Request) -> Response:
    """Forward one guarded request below ``/api/chat/oc/`` to the proxy."""
    if not _authorized(request):
        return _error(TOKEN_ERROR_BODY, 403)
    try:
        manager = _manager(request)
        upstream_path = _upstream_path(request)
        return await forward_request(request, upstream_path, manager)
    except Exception:
        return _error(PROXY_ERROR_BODY, 500)


def chat_routes() -> list[Route]:
    """Return the dashboard chat routes for the application to register."""
    return [
        Route(STATUS_PATH, status_handler, methods=["GET", "HEAD"]),
        Route(START_PATH, start_handler, methods=["POST"]),
        Route(STOP_PATH, stop_handler, methods=["POST"]),
        Route(
            f"{FORWARD_PREFIX}{{path:path}}",
            forward_handler,
            methods=[
                "GET",
                "HEAD",
                "POST",
                "PUT",
                "PATCH",
                "DELETE",
                "OPTIONS",
                "TRACE",
            ],
        ),
    ]


#: Shorter alias for the route factory.
routes = chat_routes

__all__ = [
    "MANAGER_STATE_ATTRIBUTE",
    "PAGE_TOKEN_HEADER",
    "FORWARD_PREFIX",
    "chat_routes",
    "routes",
    "status_handler",
    "start_handler",
    "stop_handler",
    "forward_handler",
]
