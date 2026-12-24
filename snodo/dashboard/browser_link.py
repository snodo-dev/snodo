"""Open and manage the local web dashboard from the terminal dashboard."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from typing import Any


def _start_server() -> tuple[Any, threading.Thread, str]:
    """Start the same read-only loopback app used by ``snodo dashboard --web``."""
    from snodo.web.app import _bind_socket, create_app, uvicorn
    from snodo.web.projects import resolve_projects
    from snodo.web.roots import load_roots

    roots = load_roots()
    projects = resolve_projects(roots, Path.cwd())
    if not projects:
        raise RuntimeError(
            "No Snodo projects found; pass --root or run this command inside a snodo project."
        )

    sock = _bind_socket()
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(projects),
            host="127.0.0.1",
            port=port,
            timeout_graceful_shutdown=2,
        )
    )
    thread = threading.Thread(
        target=server.run,
        kwargs={"sockets": [sock]},
        name="snodo-web-dashboard",
        daemon=True,
    )
    thread.start()
    return server, thread, f"http://127.0.0.1:{port}"


class BrowserLink:
    """Lazily start the web dashboard and open it in the user's browser."""

    def __init__(self) -> None:
        self._server: Any | None = None
        self._thread: threading.Thread | None = None
        self._address: str | None = None

    def open(self) -> str | None:
        """Open the dashboard, returning an error message rather than raising."""
        try:
            if self._server is None:
                self._server, self._thread, self._address = _start_server()
            assert self._address is not None
            if not webbrowser.open(self._address):
                return "Could not open the web dashboard in a browser."
            return None
        except Exception as exc:
            return f"Could not start the web dashboard: {exc}"

    def stop(self) -> None:
        """Request shutdown and wait for the background server, if started."""
        server, thread = self._server, self._thread
        if server is None:
            return
        self._server = None
        self._thread = None
        self._address = None
        server.should_exit = True
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)
