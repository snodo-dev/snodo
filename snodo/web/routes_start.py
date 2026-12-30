"""Dashboard routes for the getting-started page.

``GET /api/start`` returns the read-only view from
:func:`snodo.web.start_view.build_start_view` with the page token, the current
background work, the first task's arrival and the user's home folder added.
The view and the arrival are read away from the event loop with a short time
limit: a slow arrival is left out rather than waited for.

The module also gathers the getting-started POST routes from the three route
modules so the application can register them and derive the guarded write
paths from the same lists. No route path is written down twice.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading
from typing import Any, Callable, Iterable

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from snodo.web.routes_start_agent import routes as agent_routes
from snodo.web.routes_start_models import routes as model_routes
from snodo.web.routes_start_project import routes as project_routes
from snodo.web.start_arrival import read_arrival
from snodo.web.start_view import build_start_view

__all__ = [
    "ARRIVAL_TIMEOUT_SECONDS",
    "START_PATH",
    "VIEW_TIMEOUT_SECONDS",
    "handler",
    "routes",
    "start_routes",
    "write_paths",
]

START_PATH = "/api/start"

#: How long the view may take before an empty view is answered instead.
VIEW_TIMEOUT_SECONDS = 0.65

#: How long the first task's arrival may take before it is left out.
ARRIVAL_TIMEOUT_SECONDS = 0.25


class _TimedOut:
    """Marker for a read that did not finish in time."""


_TIMED_OUT = _TimedOut()


def _fallback_view() -> dict[str, Any]:
    """Return an empty getting-started view with the documented shape."""
    return {
        "steps": [],
        "current": None,
        "access": {"free": [], "other": [], "stored": []},
        "models": {"roles": [], "answered_before": False},
        "starters": [],
        "project": None,
        "rules": None,
        "agents": [],
        "texts": None,
        "cloud": {"on": False, "declined": False},
    }


async def _bounded(function: Callable[[], Any], timeout: float) -> Any:
    """Run *function* in a daemon thread and stop waiting after *timeout*.

    A daemon thread is used so a slow read left behind never keeps the server
    or a test process alive.
    """
    loop = asyncio.get_running_loop()
    future: asyncio.Future[Any] = loop.create_future()

    def deliver_result(value: Any) -> None:
        if not future.done():
            future.set_result(value)

    def deliver_error(error: BaseException) -> None:
        if not future.done():
            future.set_exception(error)

    def run() -> None:
        try:
            value = function()
        except BaseException as exc:
            try:
                loop.call_soon_threadsafe(deliver_error, exc)
            except RuntimeError:
                return
        else:
            try:
                loop.call_soon_threadsafe(deliver_result, value)
            except RuntimeError:
                return

    threading.Thread(
        target=run,
        name="snodo-start-read",
        daemon=True,
    ).start()
    try:
        return await asyncio.wait_for(future, timeout=timeout)
    except asyncio.TimeoutError:
        return _TIMED_OUT


def _work_view(request: Request) -> dict[str, Any] | None:
    work = getattr(request.app.state, "start_work", None)
    if work is None:
        return None
    try:
        view = work.view()
    except Exception:
        return None
    return view if isinstance(view, dict) else None


def _home_text() -> str:
    try:
        return str(Path.home())
    except Exception:
        return ""


async def handler(request: Request) -> JSONResponse:
    """GET endpoint returning the getting-started page view and live extras."""
    try:
        view = await _bounded(build_start_view, VIEW_TIMEOUT_SECONDS)
    except Exception:
        view = _TIMED_OUT
    if view is _TIMED_OUT or not isinstance(view, dict):
        body = _fallback_view()
    else:
        body = dict(view)

    arrived: dict[str, Any] | None = None
    project = body.get("project")
    if isinstance(project, dict):
        project_path = project.get("path")
        if isinstance(project_path, str) and project_path:
            try:
                loaded = await _bounded(
                    lambda: read_arrival(project_path),
                    ARRIVAL_TIMEOUT_SECONDS,
                )
            except Exception:
                loaded = _TIMED_OUT
            if loaded is not _TIMED_OUT and isinstance(loaded, dict):
                arrived = loaded

    body["page_token"] = getattr(request.app.state, "page_token", None)
    body["work"] = _work_view(request)
    body["arrived"] = arrived
    body["home"] = _home_text()
    return JSONResponse(body)


def start_routes() -> list[Route]:
    """Return the GET view and all getting-started POST routes."""
    return [
        Route(START_PATH, handler, methods=["GET", "HEAD"]),
        *model_routes,
        *project_routes,
        *agent_routes,
    ]


routes = start_routes()


def write_paths(items: Iterable[Route] | None = None) -> frozenset[str]:
    """Return the POST paths from *items* or from this module's routes."""
    selected = routes if items is None else items
    return frozenset(
        route.path
        for route in selected
        if "POST"
        in {str(method).upper() for method in (getattr(route, "methods", None) or ())}
    )
