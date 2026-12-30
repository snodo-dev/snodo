"""Run one longer getting-started action away from the web request thread.

The dashboard page starts model checks or a sign-in and then asks how the work
goes.  This helper owns the one background thread, keeps only a short bounded
tail of redacted progress lines, and returns plain data for a JSON response.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
import threading
from typing import Any

from snodo.infrastructure.plan_files import _redact

_REDACTED = "[redacted]"
_MAX_LINES = 20
_MAX_ERROR_CHARS = 500


def _redact_text(value: Any) -> str:
    """Hide key-shaped text with the project's existing redaction rules."""
    text = _redact(str(value))
    try:
        from snodo.mcp.transport import _SECRET_VALUE_RES
    except Exception:
        _SECRET_VALUE_RES = ()
    for pattern in _SECRET_VALUE_RES:
        text = pattern.sub(_REDACTED, text)
    return text


def _redact_value(value: Any) -> Any:
    """Return a plain, recursively redacted copy of a function's result."""
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, dict):
        try:
            from snodo.mcp.transport import _SECRET_KEY_RE
        except Exception:
            _SECRET_KEY_RE = None
        redacted: dict[Any, Any] = {}
        for key, item in value.items():
            safe_key = _redact_text(key) if isinstance(key, str) else key
            if _SECRET_KEY_RE is not None and _SECRET_KEY_RE.search(str(key)):
                redacted[safe_key] = _REDACTED
            else:
                redacted[safe_key] = _redact_value(item)
        return redacted
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    return value


def _error_sentence(exc: BaseException) -> str:
    """Turn an exception into one plain, redacted sentence without a trace."""
    message = " ".join(_redact_text(exc).split())
    if not message:
        message = "The work failed."
    if len(message) > _MAX_ERROR_CHARS:
        message = message[: _MAX_ERROR_CHARS - 3] + "..."
    return message


class StartWork:
    """Run one getting-started function at a time in a daemon thread.

    ``start`` refuses a second run while the first is still going.  Progress
    lines, the returned dictionary and any error are redacted; finished work
    stays visible until the next start or ``clear``.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started = False
        self._run_id = 0
        self._running = False
        self._name: str = ""
        self._lines: deque[str] = deque(maxlen=_MAX_LINES)
        self._result: dict[str, Any] | None = None
        self._error: str | None = None

    def start(
        self,
        name: str,
        function: Callable[[Callable[[str], None]], dict[str, Any] | None],
    ) -> bool:
        """Start one function, or return False while other work still runs."""
        with self._lock:
            if self._running:
                return False
            self._started = True
            self._run_id += 1
            run_id = self._run_id
            self._running = True
            self._name = name
            self._lines = deque(maxlen=_MAX_LINES)
            self._result = None
            self._error = None
            thread = threading.Thread(
                target=self._run,
                args=(run_id, function),
                name="snodo-start-work",
                daemon=True,
            )
            try:
                thread.start()
            except RuntimeError:
                self._running = False
                self._error = "The work could not be started."
                return False
        return True

    def _progress(self, run_id: int, line: Any) -> None:
        text = _redact_text(line)
        with self._lock:
            if self._run_id == run_id and self._running:
                self._lines.append(text)

    def _run(
        self,
        run_id: int,
        function: Callable[[Callable[[str], None]], dict[str, Any] | None],
    ) -> None:
        def on_line(line: str) -> None:
            self._progress(run_id, line)

        result: dict[str, Any] | None = None
        error: str | None = None
        try:
            returned = function(on_line)
            if isinstance(returned, dict):
                result = _redact_value(returned)
        except BaseException as exc:
            error = _error_sentence(exc)
        with self._lock:
            if self._run_id == run_id:
                self._result = result
                self._error = error
                self._running = False

    def view(self) -> dict[str, Any] | None:
        """Return the current or last piece of work, or None before any."""
        with self._lock:
            if not self._started:
                return None
            return {
                "name": self._name,
                "running": self._running,
                "lines": list(self._lines),
                "result": _redact_value(self._result) if self._result is not None else None,
                "error": self._error,
            }

    def clear(self) -> None:
        """Hide finished work; running work is left alone."""
        with self._lock:
            if self._running:
                return
            self._started = False
            self._name = ""
            self._lines.clear()
            self._result = None
            self._error = None
