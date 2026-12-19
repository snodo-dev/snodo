"""Manage the private opencode server behind the dashboard orchestrator chat.

One :class:`ChatProcessManager` belongs to one dashboard process.  It starts at
most one ``opencode serve`` child for one project, bound to loopback on a free
port and protected by a random password generated for that launch.  The
password and the generated opencode configuration travel through the child's
environment only.  The manager never prints the child's output, keeps only a
small redacted tail for diagnosis, and hides the address, password and
authentication header from status, errors, logs and representations.  The one
place the proxy consumes those values is the internal :meth:`_upstream` hand-
over, and its value also keeps them out of its own string form.
"""

from __future__ import annotations

from collections import deque
import base64
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import threading
import time
from typing import Any
import unicodedata

import httpx

from snodo.web.chat_config import chat_config_json
from snodo.web.chat_opencode import detect_chat_opencode

_logger = logging.getLogger(__name__)

#: How long a launch waits for ``GET /api/info`` to answer, in seconds.
_READY_TIMEOUT_SECONDS = 10.0
#: Delay between readiness probes.
_POLL_INTERVAL_SECONDS = 0.05
#: Per-probe HTTP timeout; keeps an unresponsive socket from stalling the wait.
_PROBE_TIMEOUT_SECONDS = 0.5
#: How long ``stop`` waits after SIGTERM before sending SIGKILL.
_STOP_GRACE_SECONDS = 2.0
#: How long ``stop`` waits for the SIGKILL to be reaped.
_KILL_WAIT_SECONDS = 1.0
#: How many ports a launch tries when a chosen port is taken before binding.
_PORT_ATTEMPTS = 4
#: Bounded diagnostic output kept from the child, in lines.
_OUTPUT_BUFFER_LINES = 40
#: Longest single line kept in the diagnostic buffer.
_OUTPUT_LINE_CHARS = 500
#: Replacement text for a redacted secret in the diagnostic buffer.
_REDACTED = "[redacted]"
#: Allowed model-name alphabet: letters, digits and . _ - : /
_MODEL_PATTERN = re.compile(r"[A-Za-z0-9._\-:/]+")
#: Provisioned environment variable names owned by this launch.
_PASSWORD_ENV = "OPENCODE_SERVER_PASSWORD"  # noqa: S105 - env var name, not a password
_USERNAME_ENV = "OPENCODE_SERVER_USERNAME"
_CONFIG_ENV = "OPENCODE_CONFIG_CONTENT"
_BASIC_USERNAME = "opencode"


@dataclass(frozen=True, repr=False)
class ChatUpstream:
    """The proxy-only hand-over value for the running chat server."""

    base_url: str
    auth_header: str
    project_root: str

    def __str__(self) -> str:
        return "<ChatUpstream redacted>"

    def __repr__(self) -> str:
        return "ChatUpstream(<redacted>)"

    @property
    def base_address(self) -> str:
        """Alias for :attr:`base_url`."""
        return self.base_url

    @property
    def authorization(self) -> str:
        """Alias for :attr:`auth_header`."""
        return self.auth_header

    @property
    def authorization_header(self) -> str:
        """Alias for :attr:`auth_header`."""
        return self.auth_header


@dataclass(repr=False)
class _RunningServer:
    """Private process state; never rendered with its credential."""

    process: subprocess.Popen
    project_name: str
    project_root: str
    port: int
    password: str
    version: str
    reader: threading.Thread

    def __repr__(self) -> str:
        return "<_RunningServer redacted>"

    def __str__(self) -> str:
        return "<_RunningServer redacted>"


def _error(message: str) -> dict[str, object]:
    """Return a fresh plain error mapping."""
    return {"error": message}


def _basic_header(password: str) -> str:
    """Return the Authorization header value opencode expects."""
    raw = f"{_BASIC_USERNAME}:{password}".encode("utf-8")
    token = base64.b64encode(raw).decode("ascii")
    return f"Basic {token}"


def _basic_token(password: str) -> str:
    """Return just the encoded basic-auth token for redaction."""
    raw = f"{_BASIC_USERNAME}:{password}".encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 or unicodedata.category(ch) == "Cc" for ch in text)


def _validate_start_inputs(
    project_name: Any,
    project_root: Any,
    model: Any,
) -> tuple[str, str, str | None] | dict[str, object]:
    """Validate inputs before any process or probe is started."""
    if not isinstance(project_name, str) or not project_name or _has_control_chars(project_name):
        return _error("The project name must be a non-empty string without control characters.")
    if model is not None and model != "":
        if not isinstance(model, str) or not _MODEL_PATTERN.fullmatch(model):
            return _error(
                "The model name may contain only letters, digits, dot, underscore, "
                "hyphen, colon and slash."
            )
    else:
        model = None
    try:
        candidate = Path(project_root)
        if not candidate.is_dir():
            return _error("The project root must be an existing directory.")
        resolved = str(candidate.resolve(strict=True))
        if not Path(resolved).is_dir():
            return _error("The project root must be an existing directory.")
    except (TypeError, ValueError, OSError, RuntimeError):
        return _error("The project root must be an existing directory.")
    return project_name, resolved, model


def _choose_free_port() -> int | None:
    """Return a currently free loopback port, or None if none could be bound."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])
    except OSError:
        return None


def _version_from_response(response: httpx.Response) -> str:
    """Extract the server version text from an info route answer."""
    try:
        data = response.json()
    except ValueError:
        return response.text.strip()
    if isinstance(data, dict):
        version = data.get("version")
        if isinstance(version, str):
            return version.strip()
        nested = data.get("data")
        if isinstance(nested, dict) and isinstance(nested.get("version"), str):
            return nested["version"].strip()
    return ""


def _redact_line(line: str, password: str, token: str) -> str:
    """Remove the raw password and its basic-auth form before buffering."""
    redacted = line
    if token:
        redacted = redacted.replace(token, _REDACTED)
    if password:
        redacted = redacted.replace(password, _REDACTED)
    return redacted[:_OUTPUT_LINE_CHARS]


class ChatProcessManager:
    """Start, inspect and stop the one private opencode server for the chat.

    All public operations may be called from several threads.  Every operation
    takes the manager's re-entrant state lock; :meth:`stop` is safe to call
    repeatedly and when nothing is running.
    """

    def __init__(self, ready_timeout: float | None = None) -> None:
        self._lock = threading.RLock()
        self._buffer_lock = threading.Lock()
        self._output: deque[str] = deque(maxlen=_OUTPUT_BUFFER_LINES)
        self._running: _RunningServer | None = None
        self._ready_timeout = ready_timeout
        self._stop_grace = _STOP_GRACE_SECONDS

    # -- public operations -------------------------------------------------

    def start(
        self,
        project_name: str,
        project_root: str | Path,
        model: str | None = None,
    ) -> dict[str, object]:
        """Start the server for one project, or return a plain error mapping.

        A running server for the same project is left untouched and its status
        is returned.  A running server for a different project is refused.
        """
        validated = _validate_start_inputs(project_name, project_root, model)
        if isinstance(validated, dict):
            return validated
        name, root, parsed_model = validated
        with self._lock:
            self._reap_if_exited_locked()
            if self._running is not None:
                if self._running.project_name == name and self._running.project_root == root:
                    return self._status_locked()
                return _error("A chat server is already running for another project.")

            try:
                discovery = detect_chat_opencode()
            except Exception:  # noqa: BLE001 - discovery must never raise, but be defensive
                return _error("Could not check the opencode installation.")
            if not discovery.found or not discovery.supported or not discovery.path:
                message = discovery.message or (
                    "The orchestrator chat needs opencode version 2 or later; "
                    "the coder path is unaffected."
                )
                return _error(message)

            try:
                config_text = chat_config_json(root, parsed_model)
            except Exception:  # noqa: BLE001 - never leak exception text or paths
                return _error("Could not build the chat server configuration.")

            with self._buffer_lock:
                self._output.clear()

            timeout = self._ready_timeout if self._ready_timeout is not None else _READY_TIMEOUT_SECONDS
            last_exited = False
            for attempt in range(_PORT_ATTEMPTS):
                port = _choose_free_port()
                if port is None:
                    return _error("Could not choose a local port for the chat server.")
                password = secrets.token_urlsafe(32)
                token = _basic_token(password)
                try:
                    process, reader = self._spawn(
                        discovery.path, root, port, password, token, config_text
                    )
                except (OSError, ValueError):
                    return _error("Could not start the opencode server.")

                version, exited = self._wait_until_ready(process, port, password, timeout)
                if version is not None:
                    server = _RunningServer(
                        process=process,
                        project_name=name,
                        project_root=root,
                        port=port,
                        password=password,
                        version=version or discovery.version,
                        reader=reader,
                    )
                    self._running = server
                    _logger.info("Started the chat server for project %s", name)
                    return self._status_locked()

                self._terminate_process(process, reader)
                last_exited = exited
                if not exited or attempt + 1 >= _PORT_ATTEMPTS:
                    break

            if last_exited:
                return _error("The opencode server stopped before it became ready.")
            return _error("The opencode server did not become ready in time.")

    def stop(self) -> None:
        """Stop any running server and clear its state; safe to call twice."""
        with self._lock:
            running = self._running
            self._running = None
            if running is None:
                return
            self._terminate_process(running.process, running.reader)
            _logger.info("Stopped the chat server for project %s", running.project_name)

    def status(self) -> dict[str, object]:
        """Return only running/project/version; never paths, port or credentials."""
        with self._lock:
            self._reap_if_exited_locked()
            return self._status_locked()

    def __repr__(self) -> str:
        data = self.status()
        return (
            "ChatProcessManager(running="
            f"{data['running']!r}, project={data['project']!r})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    # -- internal hand-over for the proxy module ---------------------------

    def _upstream(self) -> ChatUpstream | None:
        """Return the proxy-only hand-over value, or None when no server runs.

        INTERNAL: meant for ``snodo.web.chat_proxy`` only.  Its fields carry
        the upstream base address, the authentication header and the project
        root; its string form and representation show none of them.
        """
        with self._lock:
            self._reap_if_exited_locked()
            running = self._running
            if running is None:
                return None
            return ChatUpstream(
                base_url=f"http://127.0.0.1:{running.port}",
                auth_header=_basic_header(running.password),
                project_root=running.project_root,
            )

    def _diagnostic_output(self) -> str:
        """Return a copy of the redacted, bounded child-output buffer.

        INTERNAL: for diagnosis and tests only; never part of status, errors,
        logging or string forms.
        """
        with self._buffer_lock:
            return "\n".join(self._output)

    # -- internals ---------------------------------------------------------

    def _status_locked(self) -> dict[str, object]:
        running = self._running
        if running is None:
            return {"running": False, "project": None, "version": None}
        return {
            "running": True,
            "project": running.project_name,
            "version": running.version,
        }

    def _reap_if_exited_locked(self) -> None:
        running = self._running
        if running is not None and running.process.poll() is not None:
            self._running = None
            self._join_reader(running.reader, running.process)

    def _child_env(self, password: str, config_text: str) -> dict[str, str]:
        env = os.environ.copy()
        env.pop(_PASSWORD_ENV, None)
        env.pop(_USERNAME_ENV, None)
        env[_PASSWORD_ENV] = password
        env[_CONFIG_ENV] = config_text
        return env

    def _spawn(
        self,
        executable: str,
        project_root: str,
        port: int,
        password: str,
        token: str,
        config_text: str,
    ) -> tuple[subprocess.Popen, threading.Thread]:
        argv = [
            executable,
            "serve",
            "--hostname",
            "127.0.0.1",
            "--port",
            str(port),
        ]
        env = self._child_env(password, config_text)
        process = subprocess.Popen(  # noqa: S603 - argv list, fixed flags, no shell
            argv,
            cwd=project_root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=True,
            env=env,
        )
        reader = threading.Thread(
            target=self._drain_output,
            args=(process, password, token),
            daemon=True,
            name="chat-opencode-output",
        )
        reader.start()
        return process, reader

    def _drain_output(
        self,
        process: subprocess.Popen,
        password: str,
        token: str,
    ) -> None:
        stream = process.stdout
        if stream is None:
            return
        try:
            while True:
                try:
                    line = stream.readline()
                except (ValueError, OSError):
                    break
                if line == "":
                    break
                cleaned = _redact_line(line.rstrip("\r\n"), password, token)
                with self._buffer_lock:
                    self._output.append(cleaned)
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _wait_until_ready(
        self,
        process: subprocess.Popen,
        port: int,
        password: str,
        timeout: float,
    ) -> tuple[str | None, bool]:
        """Poll /api/info until ready; returns (version or None, exited_early)."""
        address = f"http://127.0.0.1:{port}/api/info"
        headers = {"Authorization": _basic_header(password)}
        deadline = time.monotonic() + max(0.0, timeout)
        try:
            with httpx.Client(
                timeout=_PROBE_TIMEOUT_SECONDS,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                while True:
                    if process.poll() is not None:
                        return None, True
                    try:
                        response = client.get(address, headers=headers)
                    except httpx.HTTPError:
                        response = None
                    if response is not None and response.status_code == 200:
                        return _version_from_response(response), False
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None, False
                    time.sleep(min(_POLL_INTERVAL_SECONDS, remaining))
        except Exception:  # noqa: BLE001 - a failed probe is a failed launch, not a crash
            return None, process.poll() is not None

    def _signal_group(self, process: subprocess.Popen, sig: signal.Signals) -> None:
        try:
            os.killpg(process.pid, sig)
            return
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            if sig == signal.SIGKILL:
                process.kill()
            else:
                process.terminate()
        except (ProcessLookupError, OSError):
            pass

    def _terminate_process(
        self,
        process: subprocess.Popen,
        reader: threading.Thread,
    ) -> None:
        """End the child's process group gracefully, then forcefully."""
        if process.poll() is None:
            self._signal_group(process, signal.SIGTERM)
            try:
                process.wait(timeout=self._stop_grace)
            except subprocess.TimeoutExpired:
                self._signal_group(process, signal.SIGKILL)
                try:
                    process.wait(timeout=_KILL_WAIT_SECONDS)
                except subprocess.TimeoutExpired:
                    self._signal_group(process, signal.SIGKILL)
        self._join_reader(reader, process)

    def _join_reader(self, reader: threading.Thread, process: subprocess.Popen) -> None:
        if reader is threading.current_thread():
            return
        try:
            reader.join(timeout=1.0)
        except RuntimeError:
            pass
        stream = process.stdout
        if stream is not None and reader.is_alive():
            try:
                stream.close()
            except OSError:
                pass
            try:
                reader.join(timeout=0.2)
            except RuntimeError:
                pass


__all__ = ["ChatProcessManager", "ChatUpstream"]
