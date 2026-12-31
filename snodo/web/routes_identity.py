"""Read-only identity endpoint for the local dashboard."""

from __future__ import annotations

import importlib.metadata
import logging
from pathlib import Path
import threading
import time

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from snodo import project
from snodo.web.project_choice import chosen_projects

_logger = logging.getLogger(__name__)

_WEB_DIR = Path(__file__).resolve().parent
_STATIC_DIR_NAME = "static"
_RESTART_CHECK_SECONDS = 10.0
_monotonic = time.monotonic


def _identity(path: Path) -> dict[str, str]:
    """Resolve the visible identity without reading or writing Snodo state."""
    fallback_name = path.name or str(path)
    try:
        project_id, scope = project.resolve_project_id(str(path))
        if scope == "remote" and project_id:
            return {
                "name": project_id.rstrip("/").rsplit("/", 1)[-1],
                "remote": project_id,
                "project_id": project_id,
            }
        if scope == "local" and project_id.startswith("local:"):
            return {"name": fallback_name, "remote": "local", "project_id": project_id}
    except Exception as exc:
        _logger.debug("Failed to resolve dashboard project identity: %s", exc)
    return {"name": fallback_name, "remote": "local", "project_id": "local"}


def _installed_version() -> str | None:
    """Return the installed snodo version, or None when it cannot be read."""
    try:
        return importlib.metadata.version("snodo")
    except Exception:
        return None


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Return the change time and size of every dashboard program and page file."""
    files: dict[str, tuple[int, int]] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if "__pycache__" in relative.parts:
            continue
        if relative.suffix != ".py" and relative.parts[0] != _STATIC_DIR_NAME:
            continue
        info = path.stat()
        files[relative.as_posix()] = (info.st_mtime_ns, info.st_size)
    return files


class RestartCheck:
    """Compare dashboard files and version against the start of the app."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = _WEB_DIR if root is None else Path(root)
        self._lock = threading.Lock()
        self._last_checked: float | None = None
        self._restart_needed = False
        try:
            self._files = _snapshot(self._root)
            self._version = _installed_version()
            self._ready = True
        except Exception as exc:
            _logger.debug("Failed to snapshot dashboard files at start: %s", exc)
            self._files = {}
            self._version = None
            self._ready = False

    def restart_needed(self) -> bool:
        """Return whether a restart is needed, checking at most once in 10 seconds."""
        now = _monotonic()
        with self._lock:
            if self._last_checked is not None and now - self._last_checked < _RESTART_CHECK_SECONDS:
                return self._restart_needed
            self._last_checked = now
            self._restart_needed = self._evaluate()
            return self._restart_needed

    def _evaluate(self) -> bool:
        if not self._ready:
            return False
        try:
            current = _snapshot(self._root)
            version = _installed_version()
        except Exception as exc:
            _logger.debug("Failed to check dashboard files for restart: %s", exc)
            return False
        if current != self._files:
            return True
        if self._version is not None and version is not None and version != self._version:
            return True
        return False


def start_restart_check() -> RestartCheck:
    """Take the dashboard file and version snapshot when the app is created."""
    return RestartCheck()


async def _restart_needed(request: Request) -> bool:
    check = getattr(request.app.state, "restart_check", None)
    if check is None:
        return False
    try:
        return await run_in_threadpool(check.restart_needed)
    except Exception as exc:
        _logger.debug("Failed to check whether the dashboard needs a restart: %s", exc)
        return False


async def handler(request: Request) -> JSONResponse:
    """Return the started project's identity, resolving Git off the event loop."""
    projects = chosen_projects(request)
    if projects is None:
        return JSONResponse({"error": "Unknown project."}, status_code=404)
    restart_needed = await _restart_needed(request)
    if not projects:
        return JSONResponse({
            "name": "No project",
            "remote": "local",
            "project_id": "local",
            "restart_needed": restart_needed,
        })
    path = Path(projects[0].path)
    identity = await run_in_threadpool(_identity, path)
    return JSONResponse({**identity, "restart_needed": restart_needed})
