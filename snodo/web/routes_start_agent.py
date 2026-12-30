"""Getting-started routes for connecting agents and offering snodo cloud.

The routes are a list in :data:`routes` for the dashboard to register.  Every
route is a POST with the page token in its JSON body, compared in constant
time.  Longer sign-in work runs through the shared ``StartWork`` kept in
``request.app.state.start_work``.  Answers and progress lines never carry a
token, code, person's name or email address.
"""

from __future__ import annotations

import hmac
import json
import re
from dataclasses import replace
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from snodo.start import agent_step, memory, models_step

__all__ = [
    "AGENTS_CONNECT_PATH",
    "CLOUD_CONNECT_PATH",
    "CLOUD_DECLINE_PATH",
    "TOKEN_ERROR_BODY",
    "routes",
]

AGENTS_CONNECT_PATH = "/api/start/agents/connect"
CLOUD_CONNECT_PATH = "/api/start/cloud/connect"
CLOUD_DECLINE_PATH = "/api/start/cloud/decline"

TOKEN_ERROR_BODY = {"error": "Invalid page token."}
ERROR_BODY = {"error": "The action could not be completed."}

MAX_BODY_BYTES = 64 * 1024
_MAX_ERROR_CHARS = 300

_TOO_LARGE = object()
_INVALID_JSON = object()
_EMAIL_RE = re.compile(r"\b[^\s@]+@[^\s@]+\b")
_NO_BROWSER_SENTENCE = (
    "No browser can be opened here, so run `snodo cloud login` in a terminal."
)
_BUSY_SENTENCE = "Another getting-started action is still running."


def _error(message: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status_code)


def _terminal_line(value: Any) -> str:
    """Return one redacted sign-in line for the terminal without shortening it."""
    try:
        text = models_step._sign_in_line(str(value or ""))
    except Exception:
        text = str(value or "")
    text = _EMAIL_RE.sub("[redacted]", text)
    return " ".join(text.split())


def _safe_sentence(value: Any, *, fallback: str) -> str:
    """Return one plain, redacted sentence for an answer or a work line."""
    text = _terminal_line(value)
    if not text:
        text = fallback
    if len(text) > _MAX_ERROR_CHARS:
        text = text[: _MAX_ERROR_CHARS - 3] + "..."
    return text


async def _read_json_body(request: Request) -> Any:
    """Read at most ``MAX_BODY_BYTES`` and parse one JSON value."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > MAX_BODY_BYTES:
                return _TOO_LARGE
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            return _TOO_LARGE
        if chunk:
            chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
        return _INVALID_JSON


async def _payload(request: Request) -> dict[str, Any] | JSONResponse:
    """Read a JSON object body and check its page token."""
    body = await _read_json_body(request)
    if body is _TOO_LARGE:
        return _error("Request body is too large.", 413)
    if body is _INVALID_JSON:
        return _error("Invalid JSON body.", 400)
    if not isinstance(body, dict):
        return _error("Request body must be a JSON object.", 400)
    if not _valid_token(body, request):
        return JSONResponse(dict(TOKEN_ERROR_BODY), status_code=403)
    return body


def _constant_time_text_equal(left: Any, right: Any) -> bool:
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def _valid_token(payload: dict[str, Any], request: Request) -> bool:
    expected = getattr(request.app.state, "page_token", None)
    return _constant_time_text_equal(payload.get("page_token"), expected)


def connect_agents(project: str, names: list[str]) -> Any:
    """Connect the named agents through the getting-started helper."""
    return agent_step.connect_agents(project, names)


def sign_in(*args: Any, **kwargs: Any) -> Any:
    """Sign in through the getting-started models helper."""
    return models_step.sign_in(*args, **kwargs)


def can_open_browser() -> bool:
    """Ask the cloud command whether a browser can likely be opened here."""
    from snodo.cli.commands import cloud_cmd

    return bool(cloud_cmd.can_open_browser())


def load_start(home: str | None = None) -> Any:
    """Read the small getting-started memory."""
    return memory.load_start(home)


def save_start(value: Any, home: str | None = None) -> None:
    """Write the small getting-started memory."""
    memory.save_start(value, home)


def _agent_status(item: Any) -> str:
    if bool(getattr(item, "connected", False)):
        return "connected"
    if bool(getattr(item, "connected_before", False)):
        return "connected_before"
    return "left_alone"


def _connect_result(project: str, names: list[str]) -> dict[str, Any]:
    result = connect_agents(project, names)
    agents = []
    for item in list(getattr(result, "agents", ()) or ()):
        agents.append({
            "name": str(getattr(item, "name", "") or ""),
            "status": _agent_status(item),
        })
    return {"agents": agents}


async def agents_connect_handler(request: Request) -> JSONResponse:
    """POST endpoint connecting only the named agents to the chosen project."""
    payload = await _payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    names = payload.get("names")
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return _error("Request requires names as a list of strings.", 400)
    if not names:
        return JSONResponse({"agents": []})
    try:
        current = await run_in_threadpool(load_start)
    except Exception as exc:
        return _error(
            _safe_sentence(exc, fallback="The chosen project could not be read."),
            400,
        )
    project = getattr(current, "project", None)
    if not isinstance(project, str) or not project.strip():
        return _error("No project is chosen yet.", 400)
    try:
        result = await run_in_threadpool(_connect_result, project, list(names))
    except Exception as exc:
        return _error(
            _safe_sentence(exc, fallback="The agents could not be connected."),
            400,
        )
    return JSONResponse(result)


def _result_value(result: Any, name: str, default: Any = None) -> Any:
    if isinstance(result, dict):
        return result.get(name, default)
    return getattr(result, name, default)


async def cloud_connect_handler(request: Request) -> JSONResponse:
    """POST endpoint starting the snodo cloud sign-in as background work."""
    payload = await _payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    work = getattr(request.app.state, "start_work", None)
    if work is None:
        return _error("Background work is not available.", 400)
    try:
        current = work.view()
    except Exception:
        current = None
    if isinstance(current, dict) and current.get("running"):
        return _error(_BUSY_SENTENCE, 409)
    try:
        browser = can_open_browser()
    except Exception:
        browser = False
    if not browser:
        return _error(_NO_BROWSER_SENTENCE, 400)

    def job(progress: Any) -> dict[str, Any]:
        progress("Waiting for the sign-in in the terminal.")
        progress("The sign-in address is in that terminal.")

        def on_line(line: str) -> None:
            text = _terminal_line(line)
            if not text:
                return
            print(text, flush=True)

        result = sign_in(on_line=on_line)
        ok = bool(_result_value(result, "ok", False))
        signed_in = bool(_result_value(result, "signed_in", False))
        cancelled = bool(_result_value(result, "cancelled", False))
        message = _safe_sentence(
            _result_value(result, "message", ""),
            fallback=(
                "Signed in to snodo cloud."
                if ok or signed_in
                else "Sign-in was cancelled."
                if cancelled
                else "Sign-in did not complete."
            ),
        )
        return {
            "ok": ok or signed_in,
            "signed_in": signed_in,
            "cancelled": cancelled,
            "message": message,
        }

    try:
        started = work.start("cloud", job)
    except Exception:
        started = False
    if not started:
        return _error(_BUSY_SENTENCE, 409)
    return JSONResponse({"ok": True}, status_code=202)


def _remember_declined() -> None:
    current = load_start()
    save_start(replace(current, cloud_offer_declined=True))


async def cloud_decline_handler(request: Request) -> JSONResponse:
    """POST endpoint remembering that the snodo cloud offer was declined."""
    payload = await _payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    try:
        await run_in_threadpool(_remember_declined)
    except Exception as exc:
        return _error(
            _safe_sentence(exc, fallback="The answer could not be remembered."),
            400,
        )
    return JSONResponse({"ok": True, "declined": True})


routes = [
    Route(AGENTS_CONNECT_PATH, agents_connect_handler, methods=["POST"]),
    Route(CLOUD_CONNECT_PATH, cloud_connect_handler, methods=["POST"]),
    Route(CLOUD_DECLINE_PATH, cloud_decline_handler, methods=["POST"]),
]
