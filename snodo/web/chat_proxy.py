"""Forward allow-listed dashboard chat requests to the private opencode server.

The browser talks only to the dashboard.  This module checks the method, path
and query against :mod:`snodo.web.chat_allowlist` before touching the process
manager or the network, adds the upstream basic-authentication header itself,
confines session creation to the project root of the running chat, and streams
server-sent events chunk by chunk.  Upstream addresses, credentials and
exception text never appear in a response.

The concrete manager is referenced only for typing; at runtime the function
depends on the single proxy-only hand-over method ``_upstream()`` returning an
immutable value with ``base_url``, ``auth_header`` and ``project_root`` (or
``None`` when no server runs).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator

import anyio
import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from snodo.web.chat_allowlist import check_request

if TYPE_CHECKING:
    from snodo.web.chat_process import ChatProcessManager

#: Fixed generic response body for every proxy refusal or upstream failure.
ERROR_BODY: dict[str, str] = {"error": "Chat request failed."}

#: Largest request body accepted, in bytes (one mebibyte).
MAX_BODY_BYTES = 1024 * 1024

_CONNECT_TIMEOUT_SECONDS = 5.0
_READ_TIMEOUT_SECONDS = 30.0

_SESSION_PATH = "/api/session"

#: Request headers never taken from the browser.
_DROP_REQUEST_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "upgrade",
        "accept-encoding",
    }
)

#: Response headers never returned to the browser.
_DROP_RESPONSE_HEADERS = frozenset(
    {
        "set-cookie",
        "set-cookie2",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "content-encoding",
        "server",
        "www-authenticate",
        "location",
        "content-location",
    }
)

#: Location keys a browser might use to name a directory.
_LOCATION_PATH_KEYS = frozenset(
    {
        "directory",
        "path",
        "cwd",
        "workdir",
        "workingdir",
        "working_directory",
        "workingdirectory",
        "worktree",
        "root",
        "base",
        "base_path",
        "folder",
        "workspace",
    }
)


def _error(status_code: int) -> JSONResponse:
    """Return a fixed generic JSON error response."""
    return JSONResponse(dict(ERROR_BODY), status_code=status_code)


async def _read_limited_body(request: Request) -> tuple[bytes | None, JSONResponse | None]:
    """Read the request body up to the one-mebibyte limit."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            length = int(declared)
        except ValueError:
            length = None
        if length is not None and length > MAX_BODY_BYTES:
            return None, _error(413)
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BODY_BYTES:
            return None, _error(413)
        if chunk:
            chunks.append(chunk)
    return b"".join(chunks), None


def _same_directory(value: Any, project_root: str) -> bool:
    """Return whether *value* names the resolved project root directory."""
    if not isinstance(value, str) or not value or "\x00" in value:
        return False
    try:
        candidate = Path(value)
        if not candidate.is_absolute():
            return False
        expected = Path(project_root)
        if not expected.is_absolute():
            expected = expected.resolve()
        return candidate.resolve() == expected.resolve()
    except (OSError, RuntimeError, ValueError):
        return False


def _looks_like_absolute_path(value: str) -> bool:
    if value.startswith(("/", "\\")):
        return True
    return len(value) >= 3 and value[1] == ":" and value[2] in "\\/"


def _prepare_session_body(body: bytes, project_root: str) -> bytes | None:
    """Validate or fill the session working directory, or return None."""
    if not body.strip():
        payload: Any = {}
    else:
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
    if not isinstance(payload, dict):
        return None
    location_value = payload.get("location")
    if location_value is None:
        location: dict[str, Any] = {}
    elif isinstance(location_value, dict):
        location = dict(location_value)
    else:
        return None
    for key, value in location.items():
        if key.lower() in _LOCATION_PATH_KEYS:
            if not _same_directory(value, project_root):
                return None
        elif isinstance(value, str) and _looks_like_absolute_path(value):
            if not _same_directory(value, project_root):
                return None
    if "directory" not in location:
        location["directory"] = project_root
    payload["location"] = location
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _request_headers(request: Request, auth_header: str) -> dict[str, str]:
    """Filter browser headers and add the private upstream credential."""
    headers: dict[str, str] = {}
    for name, value in request.headers.items():
        lower = name.lower()
        if lower in _DROP_REQUEST_HEADERS:
            continue
        headers[lower] = value
    headers["authorization"] = auth_header
    headers["accept-encoding"] = "identity"
    return headers


def _response_headers(
    headers: httpx.Headers,
    base_url: str,
    auth_header: str,
) -> dict[str, str]:
    """Filter upstream response headers before returning them to the browser."""
    netloc = ""
    try:
        parsed = httpx.URL(base_url)
        netloc = parsed.netloc.decode("ascii") if isinstance(parsed.netloc, bytes) else str(parsed.netloc)
    except (httpx.InvalidURL, ValueError):
        netloc = ""
    secret_address = base_url.rstrip("/")
    filtered: dict[str, str] = {}
    for name, value in headers.multi_items():
        lower = name.lower()
        if lower in _DROP_RESPONSE_HEADERS:
            continue
        if secret_address and secret_address in value:
            continue
        if netloc and netloc in value:
            continue
        if auth_header and auth_header in value:
            continue
        filtered[lower] = value
    return filtered


def _timeout(stream_candidate: bool) -> httpx.Timeout:
    read = None if stream_candidate else _READ_TIMEOUT_SECONDS
    return httpx.Timeout(
        connect=_CONNECT_TIMEOUT_SECONDS,
        read=read,
        write=_CONNECT_TIMEOUT_SECONDS,
        pool=_CONNECT_TIMEOUT_SECONDS,
    )


async def _close_quietly(resource: Any) -> None:
    try:
        await resource.aclose()
    except Exception:  # noqa: BLE001, S110 - cleanup must not mask the result
        return


def _streaming_response(
    upstream_response: httpx.Response,
    client: httpx.AsyncClient,
    headers: dict[str, str],
) -> StreamingResponse:
    """Build a response that relays *upstream_response* chunk by chunk."""
    closed = False

    async def close_upstream() -> None:
        nonlocal closed
        if closed:
            return
        closed = True
        with anyio.CancelScope(shield=True):
            await _close_quietly(upstream_response)
            await _close_quietly(client)

    async def relay() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream_response.aiter_bytes():
                if chunk:
                    yield chunk
        except (httpx.HTTPError, OSError):
            return
        finally:
            await close_upstream()

    return StreamingResponse(
        relay(),
        status_code=upstream_response.status_code,
        headers=headers,
    )


async def forward_request(
    request: Request,
    upstream_path: str,
    manager: ChatProcessManager,
) -> Response:
    """Forward one allow-listed browser request to the running chat server."""
    decision = check_request(request.method, upstream_path, request.query_params)
    if not decision.allowed:
        return _error(404)

    upstream = manager._upstream()
    if upstream is None:
        return _error(409)

    body, error = await _read_limited_body(request)
    if error is not None:
        return error
    assert body is not None

    headers = _request_headers(request, upstream.auth_header)
    if request.method == "POST" and upstream_path == _SESSION_PATH:
        prepared = _prepare_session_body(body, upstream.project_root)
        if prepared is None:
            return _error(400)
        body = prepared
        headers.setdefault("content-type", "application/json")

    url = upstream.base_url.rstrip("/") + upstream_path
    params = list(request.query_params.multi_items()) or None
    stream_candidate = request.method == "GET" and upstream_path == "/api/event"
    client = httpx.AsyncClient(
        follow_redirects=False,
        timeout=_timeout(stream_candidate),
    )
    try:
        built = client.build_request(
            request.method,
            url,
            headers=headers,
            params=params,
            content=body if body else None,
        )
        upstream_response = await client.send(built, stream=True)
    except (httpx.HTTPError, OSError):
        await _close_quietly(client)
        return _error(502)

    response_headers = _response_headers(
        upstream_response.headers,
        upstream.base_url,
        upstream.auth_header,
    )
    content_type = upstream_response.headers.get("content-type", "")
    if content_type.split(";", 1)[0].strip().lower() == "text/event-stream":
        return _streaming_response(upstream_response, client, response_headers)

    try:
        content = await upstream_response.aread()
    except (httpx.HTTPError, OSError):
        with anyio.CancelScope(shield=True):
            await _close_quietly(upstream_response)
        await _close_quietly(client)
        return _error(502)

    status_code = upstream_response.status_code
    with anyio.CancelScope(shield=True):
        await _close_quietly(upstream_response)
    await _close_quietly(client)
    return Response(
        content=content,
        status_code=status_code,
        headers=response_headers,
    )


#: Common alternative names for callers importing the forwarding function.
proxy_request = forward_request
