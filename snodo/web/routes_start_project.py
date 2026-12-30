"""Getting-started project and house-rules write routes.

These POST routes are the dashboard half of the Project and House rules
steps. Each one needs the per-process ``page_token`` in its JSON body.
Refusals and errors answer with one plain sentence and a 4xx status.
The routes are not registered in the app yet; a later change wires them in.
"""

from __future__ import annotations

import hmac
from pathlib import Path
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from snodo.project import _is_system_root_or_temp
from snodo.start.memory import load_start
from snodo.start.project_checks import ProjectCheck, check_folder
from snodo.start.project_step import (
    ProjectChoice,
    ProjectStepError,
    choose_project,
    set_up_house_rules,
)
from snodo.start.starters import StarterError
from snodo.web.projects import add_project
from snodo.web.routes_config import _INVALID_JSON, _TOO_LARGE, _read_json_body

CHECK_PATH = "/api/start/project/check"
CHOOSE_PATH = "/api/start/project/choose"
SET_UP_PATH = "/api/start/rules/set-up"

INVALID_TOKEN_BODY = {"error": "Invalid page token."}
INVALID_JSON_BODY = {"error": "Invalid JSON body."}
TOO_LARGE_BODY = {"error": "Request body is too large."}
INVALID_BODY_BODY = {"error": "Request body must be a JSON object."}
GENERIC_ERROR = "The request could not be completed."

HOME_REFUSED = (
    "Cannot initialise a Snodo project at your home directory. "
    "Create a project directory first."
)
ROOT_REFUSED = (
    "Cannot initialise a Snodo project at system root directory. "
    "Create a project directory first."
)
HIDDEN_REFUSED = "Cannot use a hidden folder for a Snodo project."


def _plain_sentence(value: Any, fallback: str = GENERIC_ERROR) -> str:
    """Collapse an error value into one plain line."""
    text = " ".join(str(value).split())
    return text or fallback


def _error(value: Any, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"error": _plain_sentence(value)}, status_code=status_code)


def _fixed_error(body: dict[str, str], status_code: int) -> JSONResponse:
    return JSONResponse(dict(body), status_code=status_code)


def _token_matches(payload: dict[str, Any], request: Request) -> bool:
    token = payload.get("page_token")
    expected = getattr(request.app.state, "page_token", None)
    if not isinstance(token, str) or not isinstance(expected, str):
        return False
    try:
        return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))
    except UnicodeError:
        return False


async def _json_object(request: Request) -> dict[str, Any] | JSONResponse:
    payload = await _read_json_body(request)
    if payload is _TOO_LARGE:
        return _fixed_error(TOO_LARGE_BODY, 413)
    if payload is _INVALID_JSON:
        return _fixed_error(INVALID_JSON_BODY, 400)
    if not isinstance(payload, dict):
        return _fixed_error(INVALID_BODY_BODY, 400)
    return payload


def _has_hidden_part(path: Path) -> bool:
    return any(
        part not in (".", "..") and part.startswith(".")
        for part in path.parts
    )


def _resolve_folder(value: Any) -> tuple[Path | None, JSONResponse | None]:
    """Expand and validate a folder; return its resolved path or a refusal."""
    if not isinstance(value, str) or not value.strip():
        return None, _error("Request requires a folder.")
    text = value.strip()
    try:
        expanded = Path(text).expanduser()
        resolved = expanded.resolve()
    except (OSError, RuntimeError) as exc:
        return None, _error(exc)
    try:
        home = Path.home().resolve()
    except (OSError, RuntimeError):
        home = None
    if home is not None and resolved == home:
        return None, _error(HOME_REFUSED)
    if _is_system_root_or_temp(expanded):
        return None, _error(ROOT_REFUSED)
    if _has_hidden_part(expanded) or _has_hidden_part(resolved):
        return None, _error(HIDDEN_REFUSED)
    return resolved, None


def _check_payload(check: ProjectCheck) -> dict[str, Any]:
    return {
        "sentence": check.sentence,
        "ok": check.ok,
        "commands": list(check.commands),
    }


def _project_payload(choice: ProjectChoice) -> dict[str, Any]:
    return {
        "path": choice.path,
        "starter": choice.starter,
        "checks": [_check_payload(check) for check in choice.checks],
    }


async def check_handler(request: Request) -> JSONResponse:
    """Answer the readiness checks of a folder without writing anything."""
    payload = await _json_object(request)
    if isinstance(payload, JSONResponse):
        return payload
    if not _token_matches(payload, request):
        return _fixed_error(INVALID_TOKEN_BODY, 403)
    folder, refusal = _resolve_folder(payload.get("folder"))
    if refusal is not None:
        return refusal
    assert folder is not None
    try:
        checks = await run_in_threadpool(check_folder, folder)
    except Exception as exc:
        return _error(exc)
    return JSONResponse({"checks": [_check_payload(check) for check in checks]})


async def choose_handler(request: Request) -> JSONResponse:
    """Create a starter or remember an existing folder, and answer its checks."""
    payload = await _json_object(request)
    if isinstance(payload, JSONResponse):
        return payload
    if not _token_matches(payload, request):
        return _fixed_error(INVALID_TOKEN_BODY, 403)
    folder, refusal = _resolve_folder(payload.get("folder"))
    if refusal is not None:
        return refusal
    assert folder is not None
    starter_value = payload.get("starter")
    if starter_value is not None and not isinstance(starter_value, str):
        return _error("starter must be text.")
    starter = starter_value.strip() if isinstance(starter_value, str) else None
    if starter == "":
        starter = None
    try:
        choice = await run_in_threadpool(
            choose_project,
            starter_id=starter,
            folder=str(folder),
        )
    except (ProjectStepError, StarterError, ValueError, OSError, RuntimeError) as exc:
        return _error(exc)
    except Exception as exc:
        return _error(exc)
    return JSONResponse({"project": _project_payload(choice)})


async def set_up_handler(request: Request) -> JSONResponse:
    """Write the chosen project's house rules after a real yes."""
    payload = await _json_object(request)
    if isinstance(payload, JSONResponse):
        return payload
    if not _token_matches(payload, request):
        return _fixed_error(INVALID_TOKEN_BODY, 403)
    trusted = payload.get("trusted") is True
    test_value = payload.get("test_command")
    if test_value is not None and not isinstance(test_value, str):
        return _error("test_command must be text.")
    test_command = test_value if isinstance(test_value, str) else None
    remembered = load_start().project
    if not isinstance(remembered, str) or not remembered.strip():
        return _error("No project is chosen yet.")
    folder, refusal = _resolve_folder(remembered)
    if refusal is not None:
        return refusal
    assert folder is not None
    try:
        result = await run_in_threadpool(
            set_up_house_rules,
            str(folder),
            trusted=trusted,
            test_command=test_command,
        )
    except (ProjectStepError, StarterError, ValueError, OSError, RuntimeError) as exc:
        return _error(exc)
    except Exception as exc:
        return _error(exc)
    if result.done:
        try:
            add_project(request.app, result.project)
        except Exception as exc:
            return _error(exc)
    return JSONResponse({"sentence": result.sentence, "set_up": result.set_up})


routes = [
    Route(CHECK_PATH, check_handler, methods=["POST"]),
    Route(CHOOSE_PATH, choose_handler, methods=["POST"]),
    Route(SET_UP_PATH, set_up_handler, methods=["POST"]),
]

__all__ = [
    "CHECK_PATH",
    "CHOOSE_PATH",
    "SET_UP_PATH",
    "routes",
    "check_handler",
    "choose_handler",
    "set_up_handler",
]
