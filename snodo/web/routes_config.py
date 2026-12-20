"""Dashboard read, preview, and guarded save endpoints for the user config."""

from __future__ import annotations

import hmac
import json
import os as os  # Re-exported so tests can patch the os module through this handler module.
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from snodo.config_store import (
    CONFIG_EDIT_ERROR,
    ConfigEditError,
    ConfigEtagMismatch,
    ConfigReadError,
    backup_config,
    preview_config,
    read_config_file,
    write_config,
)
from snodo.config_view import get_config_view

#: Fixed generic error response; never includes exception or file text.
ERROR_BODY = {"error": "Internal server error"}
INVALID_TOKEN_BODY = {"error": "Invalid page token."}
#: Maximum accepted request body size, in bytes.
MAX_BODY_BYTES = 64 * 1024

_TOO_LARGE = object()
_INVALID_JSON = object()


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


def _input(payload: Any) -> tuple[str, list[dict[str, Any]]] | JSONResponse:
    if not isinstance(payload, dict):
        return JSONResponse({"error": "Request body must be a JSON object."}, status_code=400)
    etag = payload.get("etag")
    edits = payload.get("edits")
    if not isinstance(etag, str) or not isinstance(edits, list):
        return JSONResponse({"error": "Request requires etag and edits."}, status_code=400)
    if not all(isinstance(edit, dict) for edit in edits):
        return JSONResponse({"error": "Each edit must be an object."}, status_code=400)
    return etag, edits


def _constant_time_text_equal(left: Any, right: Any) -> bool:
    if not isinstance(left, str) or not isinstance(right, str):
        return False
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def _valid_token(payload: dict[str, Any], request: Request) -> bool:
    token = payload.get("page_token")
    expected = request.app.state.page_token
    return _constant_time_text_equal(token, expected)


def _projection() -> dict[str, Any]:
    result = get_config_view()
    if result.get("available"):
        result = dict(result)
        result["etag"] = read_config_file().etag
    return result


def _preview(etag: str, edits: list[dict[str, Any]]) -> dict[str, Any] | JSONResponse:
    try:
        result = preview_config(etag, edits)
    except ConfigReadError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except ConfigEtagMismatch as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except ConfigEditError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    except Exception:
        return JSONResponse(ERROR_BODY, status_code=500)
    public = {key: value for key, value in result.items() if key != "text"}
    if not result["valid"]:
        return JSONResponse({**public, "error": CONFIG_EDIT_ERROR}, status_code=422)
    return result


async def handler(request: Any) -> JSONResponse:
    """GET endpoint returning the allowlisted configuration projection."""
    if request.method != "GET":
        return JSONResponse({"error": "Method not allowed"}, status_code=405)
    try:
        result = await run_in_threadpool(_projection)
    except Exception:
        return JSONResponse(ERROR_BODY, status_code=500)
    if result.get("available"):
        result["page_token"] = request.app.state.page_token
    return JSONResponse(result)


async def preview_handler(request: Request) -> JSONResponse:
    """Preview allowlisted config edits without writing the config file."""
    payload = await _read_json_body(request)
    if payload is _TOO_LARGE:
        return JSONResponse({"error": "Request body is too large."}, status_code=413)
    if payload is _INVALID_JSON:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    parsed = _input(payload)
    if isinstance(parsed, JSONResponse):
        return parsed
    etag, edits = parsed
    result = await run_in_threadpool(_preview, etag, edits)
    if isinstance(result, JSONResponse):
        return result
    return JSONResponse({key: value for key, value in result.items() if key != "text"})


async def save_handler(request: Request) -> JSONResponse:
    """Validate, back up, and atomically save allowlisted config edits."""
    payload = await _read_json_body(request)
    if payload is _TOO_LARGE:
        return JSONResponse({"error": "Request body is too large."}, status_code=413)
    if payload is _INVALID_JSON:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    parsed = _input(payload)
    if isinstance(parsed, JSONResponse):
        return parsed
    etag, edits = parsed
    if not _valid_token(payload, request):
        return JSONResponse(dict(INVALID_TOKEN_BODY), status_code=403)
    result = await run_in_threadpool(_preview, etag, edits)
    if isinstance(result, JSONResponse):
        return result
    try:
        backup_name = await run_in_threadpool(backup_config)
    except ConfigReadError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception:
        return JSONResponse(ERROR_BODY, status_code=500)
    try:
        await run_in_threadpool(write_config, etag, result["text"])
    except ConfigEtagMismatch as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except Exception:
        return JSONResponse(ERROR_BODY, status_code=500)
    try:
        refreshed = await run_in_threadpool(_projection)
    except Exception:
        return JSONResponse(ERROR_BODY, status_code=500)
    if refreshed.get("available"):
        refreshed["page_token"] = request.app.state.page_token
    refreshed["backup"] = backup_name
    return JSONResponse(refreshed)
