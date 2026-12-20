"""Protocol read, preview, and guarded save endpoints."""

from __future__ import annotations

import hmac
import json
import os as os  # Re-exported so tests can patch the os module through this handler module.
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse

from snodo.protocol_proposal import (
    consume_protocol_proposal,
    read_protocol_proposal,
)
from snodo.protocol_store import (
    PROTOCOL_INVALID_ERROR,
    ProtocolBackupError,
    ProtocolBackupInvalid,
    ProtocolBackupNameError,
    ProtocolBackupNotFound,
    ProtocolEditError,
    ProtocolEtagMismatch,
    ProtocolReadError,
    ProtocolWriteError,
    backup_protocol,
    list_protocol_backups,
    preview_protocol,
    read_protocol,
    restore_protocol,
    write_protocol,
)
from snodo.web.protocol import protocol_view


def _project(request: Request, name: Any) -> Any:
    return next((item for item in request.app.state.projects if item.name == name), None)


def _input(payload: Any) -> tuple[Any, str, list[dict[str, Any]]] | JSONResponse:
    if not isinstance(payload, dict):
        return JSONResponse({"error": "Request body must be a JSON object."}, status_code=400)
    project = payload.get("project")
    etag = payload.get("etag")
    edits = payload.get("edits")
    if not isinstance(project, str) or not isinstance(etag, str) or not isinstance(edits, list):
        return JSONResponse({"error": "Request requires project, etag, and edits."}, status_code=400)
    if not all(isinstance(edit, dict) for edit in edits):
        return JSONResponse({"error": "Each edit must be an object."}, status_code=400)
    return project, etag, edits


def _constant_time_text_equal(left: str, right: str) -> bool:
    try:
        return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
    except UnicodeError:
        return False


def _valid_token(payload: dict[str, Any], request: Request) -> bool:
    token = payload.get("page_token")
    expected = request.app.state.page_token
    return isinstance(token, str) and _constant_time_text_equal(token, expected)


def _restore_input(payload: Any) -> tuple[Any, str, str] | JSONResponse:
    if not isinstance(payload, dict):
        return JSONResponse({"error": "Request body must be a JSON object."}, status_code=400)
    project = payload.get("project")
    name = payload.get("name")
    etag = payload.get("etag")
    if not isinstance(project, str) or not isinstance(name, str) or not isinstance(etag, str):
        return JSONResponse({"error": "Request requires project, name, and etag."}, status_code=400)
    return project, name, etag


def _preview(project: Any, etag: str, edits: list[dict[str, Any]]) -> dict[str, Any] | JSONResponse:
    try:
        result = preview_protocol(project, etag, edits)
    except ProtocolReadError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except ProtocolEtagMismatch as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except ProtocolEditError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    if not result["valid"]:
        return JSONResponse({**result, "error": PROTOCOL_INVALID_ERROR}, status_code=422)
    return result


async def handler(request: Request) -> JSONResponse:
    """Return protocol details for the selected project."""
    project_name = request.query_params.get("project")
    if not project_name:
        return JSONResponse({"error": "Missing required query value: project."}, status_code=400)
    project = _project(request, project_name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    result = protocol_view(project)
    if "error" not in result:
        result["page_token"] = request.app.state.page_token
    return JSONResponse(result, status_code=400 if "error" in result else 200)


async def proposal_handler(request: Request) -> JSONResponse:
    """Return the pending protocol proposal for the selected project."""
    project_name = request.query_params.get("project")
    if not project_name:
        return JSONResponse({"error": "Missing required query value: project."}, status_code=400)
    project = _project(request, project_name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    proposal = read_protocol_proposal(str(project.path))
    if proposal is None:
        return JSONResponse(None)
    try:
        current_etag = read_protocol(project).etag
    except ProtocolReadError:
        stale = True
    else:
        stale = proposal.get("etag") != current_etag
    return JSONResponse({
        "edits": proposal["edits"],
        "etag": proposal["etag"],
        "justification": proposal["justification"],
        "evidence_refs": proposal.get("evidence_refs", []),
        "proposed_by": proposal.get("proposed_by"),
        "timestamp": proposal.get("timestamp"),
        "stale": stale,
    })


async def write_handler(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    parsed = _input(payload)
    if isinstance(parsed, JSONResponse):
        return parsed
    name, etag, edits = parsed
    project = _project(request, name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    result = _preview(project, etag, edits)
    if isinstance(result, JSONResponse):
        return result
    return JSONResponse({key: value for key, value in result.items() if key != "text"})


async def save_handler(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    parsed = _input(payload)
    if isinstance(parsed, JSONResponse):
        return parsed
    name, etag, edits = parsed
    expected = request.app.state.page_token
    if not _valid_token(payload, request):
        return JSONResponse({"error": "Invalid page token."}, status_code=403)
    project = _project(request, name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    result = _preview(project, etag, edits)
    if isinstance(result, JSONResponse):
        return result
    try:
        backup_name = backup_protocol(project)
    except ProtocolReadError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except ProtocolBackupError as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    try:
        write_protocol(project, etag, result["text"])
    except ProtocolEtagMismatch as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except ProtocolWriteError as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    timestamp = payload.get("timestamp")
    if isinstance(timestamp, str):
        consume_protocol_proposal(
            str(project.path),
            {"timestamp": timestamp, "etag": etag, "edits": edits},
        )
    refreshed = protocol_view(project)
    refreshed["page_token"] = expected
    refreshed["backup"] = backup_name
    return JSONResponse(refreshed)


async def backups_handler(request: Request) -> JSONResponse:
    """Return the protocol backups for the selected project, newest first."""
    project_name = request.query_params.get("project")
    if not project_name:
        return JSONResponse({"error": "Missing required query value: project."}, status_code=400)
    project = _project(request, project_name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    return JSONResponse(list_protocol_backups(project))


async def restore_handler(request: Request) -> JSONResponse:
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)
    parsed = _restore_input(payload)
    if isinstance(parsed, JSONResponse):
        return parsed
    name, backup_name, etag = parsed
    expected = request.app.state.page_token
    if not _valid_token(payload, request):
        return JSONResponse({"error": "Invalid page token."}, status_code=403)
    project = _project(request, name)
    if project is None:
        return JSONResponse({"error": "Project not found."}, status_code=404)
    try:
        replaced_backup = restore_protocol(project, backup_name, etag)
    except (ProtocolBackupNameError, ProtocolBackupNotFound, ProtocolBackupInvalid) as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    except ProtocolEtagMismatch as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except ProtocolReadError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except ProtocolWriteError as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    except ProtocolBackupError as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    refreshed = protocol_view(project)
    refreshed["page_token"] = expected
    refreshed["backup"] = replaced_backup
    return JSONResponse(refreshed)
