"""Loopback-only Starlette application for the local dashboard."""

from __future__ import annotations

from contextlib import asynccontextmanager
import getpass
import logging
import os
import secrets
import sys
import threading
import webbrowser
from urllib.parse import urlsplit
import socket
from pathlib import Path
from typing import Callable, Iterable, Mapping, TextIO

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from snodo.web.chat_process import ChatProcessManager
from snodo.web.projects import Project
from snodo.web.routes_chat import MANAGER_STATE_ATTRIBUTE, chat_routes
from snodo.web.routes_chat_models import chat_model_routes
from snodo.web.routes_chat_questions import chat_question_routes
from snodo.web.routes_config import (
    handler as config_handler,
    preview_handler as config_handler_preview,
    save_handler as config_handler_save,
)
from snodo.web.routes_delivery import handler as delivery_handler
from snodo.web.routes_gates import handler as gates_handler
from snodo.web.routes_identity import (
    handler as identity_handler,
    start_restart_check,
)
from snodo.web.routes_mail import handler as mail_handler
from snodo.web.routes_now import handler as now_handler
from snodo.web.routes_plan_detail import handler as plan_detail_handler
from snodo.web.routes_plan_links import handler as plan_links_handler
from snodo.web.routes_plan_stage import handler as plan_stage_handler
from snodo.web.routes_plans import handler as plans_handler
from snodo.web.routes_protocol import (
    backups_handler as protocol_handler_backups,
    handler as protocol_handler,
    proposal_handler as protocol_handler_proposal,
    restore_handler as protocol_handler_restore,
    save_handler as protocol_handler_save,
    write_handler as protocol_handler_write,
)
from snodo.web.routes_spec import handler as spec_handler
from snodo.web.routes_start import (
    routes as start_routes,
    write_paths as start_write_paths,
)
from snodo.web.routes_stats import handler as stats_handler
from snodo.web.start_work import StartWork

_STATIC_DIR = Path(__file__).resolve().parent / "static"


_CHAT_PREFIX = "/api/chat/"
_PROTOCOL_WRITE_PATHS = {"/api/protocol/preview", "/api/protocol/save", "/api/protocol/restore"}
_CONFIG_WRITE_PATHS = {"/api/config/preview", "/api/config/save"}
_START_WRITE_PATHS = start_write_paths(start_routes)
_WRITE_PATHS = _PROTOCOL_WRITE_PATHS | _CONFIG_WRITE_PATHS | _START_WRITE_PATHS


async def _buffer_body(receive: Callable) -> tuple[bytes, Callable]:
    """Read an HTTP request body and return it with a receive that replays it."""
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    body = b"".join(chunks)
    delivered = False

    async def replay() -> dict:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return body, replay


class _RequestGuard:
    """Reject non-read methods, non-loopback Host headers and cross-origin writes."""

    def __init__(self, app: Callable) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        host = headers.get(b"host", b"").decode("latin-1").lower()
        path = scope.get("path", "")
        method = scope["method"]
        if not _is_loopback_host(host):
            response: Response = PlainTextResponse("Invalid Host header", status_code=400)
        elif path.startswith(_CHAT_PREFIX) and method in {"POST", "PATCH"}:
            if headers.get(b"origin") and urlsplit(headers[b"origin"].decode("latin-1")).netloc.lower() != host:
                response = PlainTextResponse("Invalid Origin header", status_code=403)
            else:
                body, replay = await _buffer_body(receive)
                content_type = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
                if body and content_type != b"application/json":
                    response = PlainTextResponse("JSON content type required", status_code=415)
                else:
                    await self.app(scope, replay, send)
                    return
        elif method == "POST":
            if path not in _WRITE_PATHS:
                response = PlainTextResponse("Method not allowed", status_code=405)
            elif headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower() != b"application/json":
                response = PlainTextResponse("JSON content type required", status_code=415)
            elif headers.get(b"origin") and urlsplit(headers[b"origin"].decode("latin-1")).netloc.lower() != host:
                response = PlainTextResponse("Invalid Origin header", status_code=403)
            else:
                await self.app(scope, receive, send)
                return
        elif method not in {"GET", "HEAD"}:
            response = PlainTextResponse("Method not allowed", status_code=405)
        else:
            if method == "HEAD":
                scope = {**scope, "method": "GET"}

                async def send_without_body(message: dict) -> None:
                    if message["type"] == "http.response.body":
                        message = {**message, "body": b""}
                    await send(message)

                await self.app(scope, receive, send_without_body)
            else:
                await self.app(scope, receive, send)
            return
        await response(scope, receive, send)


def _is_loopback_host(host: str) -> bool:
    if host in {"localhost", "127.0.0.1", "[::1]"}:
        return True
    if host.startswith("localhost:") or host.startswith("127.0.0.1:"):
        port = host.rpartition(":")[2]
        return port.isdigit()
    if host.startswith("[::1]:"):
        return host[6:].isdigit()
    return False


def _contains_folder(project: Project, folder: Path) -> bool:
    try:
        root = Path(project.path).resolve()
    except OSError:
        return False
    return folder == root or root in folder.parents


async def _projects_handler(request: Request) -> JSONResponse:
    started = getattr(request.app.state, "start_folder", Path.cwd())
    try:
        started = Path(started).resolve()
    except OSError:
        pass
    return JSONResponse([
        {
            "name": project.name,
            "path": str(project.path),
            "current": _contains_folder(project, started),
        }
        for project in request.app.state.projects
    ])


async def _index_handler(request: Request) -> Response:
    index = _STATIC_DIR / "index.html"
    if index.is_file():
        return FileResponse(index)
    return PlainTextResponse("Dashboard files are missing.")


@asynccontextmanager
async def _lifespan(app: Starlette):
    """Stop the chat process manager when the dashboard shuts down."""
    try:
        yield
    finally:
        manager = getattr(app.state, MANAGER_STATE_ATTRIBUTE, None)
        if manager is not None:
            await run_in_threadpool(manager.stop)


def create_app(projects: Iterable[Project]) -> Starlette:
    """Create the local dashboard application for the supplied projects."""
    routes = [
        Route("/api/projects", _projects_handler, methods=["GET", "HEAD"]),
        Route("/api/config", config_handler, methods=["GET", "HEAD"]),
        Route("/api/config/preview", config_handler_preview, methods=["POST"]),
        Route("/api/config/save", config_handler_save, methods=["POST"]),
        Route("/api/identity", identity_handler, methods=["GET", "HEAD"]),
        Route("/api/now", now_handler, methods=["GET", "HEAD"]),
        Route("/api/now/spec", spec_handler, methods=["GET", "HEAD"]),
        Route("/api/plans", plans_handler, methods=["GET", "HEAD"]),
        Route("/api/plan", plan_detail_handler, methods=["GET", "HEAD"]),
        Route("/api/plan/links", plan_links_handler, methods=["GET", "HEAD"]),
        Route("/api/plan/stage", plan_stage_handler, methods=["GET", "HEAD"]),
        Route("/api/mail", mail_handler, methods=["GET", "HEAD"]),
        Route("/api/protocol", protocol_handler, methods=["GET", "HEAD"]),
        Route("/api/protocol/backups", protocol_handler_backups, methods=["GET", "HEAD"]),
        Route("/api/protocol/proposal", protocol_handler_proposal, methods=["GET", "HEAD"]),
        Route("/api/protocol/preview", protocol_handler_write, methods=["POST"]),
        Route("/api/protocol/save", protocol_handler_save, methods=["POST"]),
        Route("/api/protocol/restore", protocol_handler_restore, methods=["POST"]),
        Route("/api/delivery", delivery_handler, methods=["GET", "HEAD"]),
        Route("/api/stats", stats_handler, methods=["GET", "HEAD"]),
        Route("/api/gates", gates_handler, methods=["GET", "HEAD"]),
        *start_routes,
        *chat_routes(),
        *chat_question_routes(),
        *chat_model_routes(),
        Route("/", _index_handler, methods=["GET", "HEAD"]),
        Mount("/static", app=StaticFiles(directory=_STATIC_DIR, check_dir=False), name="static"),
    ]
    app = Starlette(routes=routes, middleware=[Middleware(_RequestGuard)], lifespan=_lifespan)
    app.state.projects = list(projects)
    app.state.start_folder = Path.cwd()
    app.state.page_token = secrets.token_urlsafe(32)
    app.state.start_work = StartWork()
    app.state.restart_check = start_restart_check()
    setattr(app.state, MANAGER_STATE_ATTRIBUTE, ChatProcessManager())
    return app


#: Where a dashboard started without --port begins looking for a free port.
#: Kept clear of the `snodo serve` range (55441 and up) so the two never compete.
DASHBOARD_PORT_START = 44331

#: How many consecutive ports a no---port dashboard tries before giving up.
_PORT_SCAN_ATTEMPTS = 64


def _bind_socket(port: int | None = None) -> socket.socket:
    """Bind loopback at the requested port, or at the first free port from 44331 up."""
    if port is not None:
        return _bind_one(port)
    for candidate in range(DASHBOARD_PORT_START, DASHBOARD_PORT_START + _PORT_SCAN_ATTEMPTS):
        try:
            return _bind_one(candidate)
        except RuntimeError:
            continue
    raise RuntimeError(
        f"No free dashboard port in {DASHBOARD_PORT_START}-"
        f"{DASHBOARD_PORT_START + _PORT_SCAN_ATTEMPTS - 1}; pass --port to choose one"
    )


def _bind_one(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError as exc:
        sock.close()
        raise RuntimeError(f"Port {port} is in use") from exc
    sock.listen(socket.SOMAXCONN)
    return sock


SSH_ENV_NAMES = ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")
SSH_NOTICE = (
    "You are on a server. On your own computer, run this and then open the "
    "address there:"
)


def in_ssh_session(environ: Mapping[str, str] | None = None) -> bool:
    """Return whether this process is running inside an ssh session."""
    env = os.environ if environ is None else environ
    return any(env.get(name) for name in SSH_ENV_NAMES)


def _ssh_user() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USER") or os.environ.get("LOGNAME") or ""


def _ssh_server_address(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    fields = str(env.get("SSH_CONNECTION") or "").split()
    if len(fields) >= 3 and fields[2]:
        host = fields[2].strip()
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        return host
    return socket.gethostname()


def ssh_tunnel_command(
    port: int,
    *,
    environ: Mapping[str, str] | None = None,
    user: str | None = None,
    host: str | None = None,
) -> str:
    """Return the ssh command that forwards *port* to the person's computer."""
    user = _ssh_user() if user is None else user
    host = _ssh_server_address(environ) if host is None else host
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return f"ssh -N -L {port}:127.0.0.1:{port} {user}@{host}"


def ssh_tunnel_lines(
    port: int, environ: Mapping[str, str] | None = None
) -> tuple[str, str]:
    """Return the server notice and the indented tunnel command for *port*."""
    return SSH_NOTICE, f"  {ssh_tunnel_command(port, environ=environ)}"


def _print_ssh_tunnel(port: int, stdout: TextIO) -> None:
    notice, command = ssh_tunnel_lines(port)
    print(notice, file=stdout, flush=True)
    print(command, file=stdout, flush=True)


def _port_from_url(url: str) -> int:
    port = urlsplit(url).port
    return port if port is not None else DASHBOARD_PORT_START


def _offer_browser(url: str, stdin: TextIO, stdout: TextIO, opener: Callable[[str], bool]) -> None:
    """Offer to open the dashboard without blocking the server or its shutdown."""
    if in_ssh_session():
        _print_ssh_tunnel(_port_from_url(url), stdout)
        return
    if not (stdin.isatty() and stdout.isatty()):
        return
    print("Press Enter to open it in your browser (Ctrl+C stops the server).", file=stdout, flush=True)

    def wait_and_open() -> None:
        try:
            if not stdin.readline():
                return
            try:
                opened = opener(url)
            except Exception:
                opened = False
            if not opened:
                print(f"Browser could not be opened; visit {url}", file=stdout, flush=True)
        except Exception:
            logging.getLogger(__name__).exception("Browser prompt failed")

    threading.Thread(target=wait_and_open, daemon=True).start()


def serve(
    projects: Iterable[Project],
    port: int | None = None,
    on_ready: Callable[[str], None] | None = None,
    page: str | None = None,
) -> None:
    """Run the dashboard on loopback on the first free port from 44331 upward by default.

    ``on_ready`` receives the dashboard address once the port is bound, before the
    server runs; when given, it replaces the default first line. ``page`` is appended
    to the address opened in the browser, such as ``#/now`` or ``#/start``.
    """
    sock = _bind_socket(port)
    selected_port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{selected_port}"
    if on_ready is None:
        print(f"Serving Snodo dashboard at {url}")
    else:
        on_ready(url)
    browser_url = url + (page or "")
    if in_ssh_session():
        if not getattr(on_ready, "handles_remote_hint", False):
            _print_ssh_tunnel(selected_port, sys.stdout)
    else:
        _offer_browser(browser_url, sys.stdin, sys.stdout, webbrowser.open)
    config = uvicorn.Config(
        create_app(projects),
        host="127.0.0.1",
        port=selected_port,
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)
    server.run(sockets=[sock])
