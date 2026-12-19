"""Dashboard routes for pending operator questions and their answers.

Questions live in the project's transient ``.snodo/questions`` directory and are
read and written only through :mod:`snodo.web.chat_questions`.  Both routes
require the per-process page token in the ``X-Snodo-Page-Token`` header,
compared in constant time by the shared check from
:mod:`snodo.web.routes_chat`.  A project is resolved by name from the projects
the app already serves, never by a client-supplied path.  Error bodies are fixed
mappings and never include paths or exception text.
"""

from __future__ import annotations

import json
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from snodo.web.chat_questions import answer_question, pending_questions
from snodo.web.routes_chat import PAGE_TOKEN_HEADER, TOKEN_ERROR_BODY, _authorized

#: Fixed dashboard route paths.
QUESTIONS_PATH = "/api/chat/questions"
ANSWER_PATH = "/api/chat/questions/answer"

#: Maximum accepted request body size, in bytes.
MAX_BODY_BYTES = 128 * 1024

ERROR_BODY = {"error": "Internal server error"}
UNKNOWN_PROJECT_BODY = {"error": "Unknown project."}
INVALID_ANSWER_BODY = {"error": "Invalid answer."}
UNKNOWN_QUESTION_BODY = {"error": "No such question."}
ALREADY_ANSWERED_BODY = {"error": "Already answered."}

_INVALID_BODY = object()


def _error(body: dict[str, str], status_code: int) -> JSONResponse:
    return JSONResponse(dict(body), status_code=status_code)


def _project(request: Request, name: Any) -> Any:
    if not isinstance(name, str) or not name:
        return None
    return next((item for item in request.app.state.projects if item.name == name), None)


async def _read_json_body(request: Request) -> Any:
    """Read at most ``MAX_BODY_BYTES`` and parse one JSON value."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            return _INVALID_BODY
        if chunk:
            chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
        return _INVALID_BODY


async def questions_handler(request: Request) -> JSONResponse:
    """GET endpoint listing pending questions for one project."""
    if not _authorized(request):
        return _error(TOKEN_ERROR_BODY, 403)
    project = _project(request, request.query_params.get("project"))
    if project is None:
        return _error(UNKNOWN_PROJECT_BODY, 404)
    try:
        records = await run_in_threadpool(pending_questions, project.path)
    except Exception:
        return _error(ERROR_BODY, 500)
    return JSONResponse({"questions": records})


async def answer_handler(request: Request) -> JSONResponse:
    """POST endpoint recording the first answer for one pending question."""
    if not _authorized(request):
        return _error(TOKEN_ERROR_BODY, 403)
    try:
        payload = await _read_json_body(request)
    except Exception:
        return _error(ERROR_BODY, 500)
    if not isinstance(payload, dict):
        return _error(INVALID_ANSWER_BODY, 400)
    project = _project(request, payload.get("project"))
    if project is None:
        name = payload.get("project")
        if not isinstance(name, str) or not name:
            return _error(INVALID_ANSWER_BODY, 400)
        return _error(UNKNOWN_PROJECT_BODY, 404)
    question_id = payload.get("id")
    answers = payload.get("answers")
    declined = payload.get("declined", False)
    try:
        result = await run_in_threadpool(
            answer_question, project.path, question_id, answers, declined
        )
    except Exception:
        return _error(ERROR_BODY, 500)
    if result == "ok":
        return JSONResponse({"ok": True})
    if result == "invalid":
        return _error(INVALID_ANSWER_BODY, 400)
    if result == "unknown":
        return _error(UNKNOWN_QUESTION_BODY, 404)
    if result == "answered":
        return _error(ALREADY_ANSWERED_BODY, 409)
    return _error(ERROR_BODY, 500)


def chat_question_routes() -> list[Route]:
    """Return the dashboard question routes for the application to register."""
    return [
        Route(QUESTIONS_PATH, questions_handler, methods=["GET", "HEAD"]),
        Route(ANSWER_PATH, answer_handler, methods=["POST"]),
    ]


#: Shorter alias for the route factory.
routes = chat_question_routes

__all__ = [
    "QUESTIONS_PATH",
    "ANSWER_PATH",
    "MAX_BODY_BYTES",
    "PAGE_TOKEN_HEADER",
    "TOKEN_ERROR_BODY",
    "ERROR_BODY",
    "UNKNOWN_PROJECT_BODY",
    "INVALID_ANSWER_BODY",
    "UNKNOWN_QUESTION_BODY",
    "ALREADY_ANSWERED_BODY",
    "questions_handler",
    "answer_handler",
    "chat_question_routes",
    "routes",
]
