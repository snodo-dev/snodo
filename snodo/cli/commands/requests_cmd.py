"""Show and end the requests that orchestrators leave for the person (ADR 083).

FILE: snodo/cli/commands/requests_cmd.py

A request is plain text from an agent: it is never signed, grants no permission,
and this command never runs its suggested command. The listing says so and
redacts likely credentials before printing or emitting them as JSON.
"""

from __future__ import annotations

import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import typer

from snodo.infrastructure.cloud_sync import push_pending_events

NOTICE = "These are texts of agents; nothing has been run."

# Token shapes and credential-bearing URL parts that must not be printed.
_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{8,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{8,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    # URLs with embedded credentials or a token/secret in the query string.
    re.compile(r"(https?://)([^/\s:@]+):([^/\s@]+)@"),
    re.compile(
        r"(?i)([?&](?:token|access_token|key|api_key|secret|password|signature)=)[^&\s]+"
    ),
    # Well-known webhook paths.
    re.compile(r"(https://hooks\.slack\.com/services/)[A-Za-z0-9/_-]+"),
    re.compile(r"(https://(?:discord\.com|discordapp\.com)/api/webhooks/)[A-Za-z0-9/_-]+"),
]

_REDACTED = "[REDACTED]"


def redact_secrets(value: str) -> str:
    """Replace likely credentials in *value* so displayed text stays safe."""
    result = value
    result = _SECRET_PATTERNS[8].sub(lambda m: m.group(1) + _REDACTED + "@", result)
    for index in (10, 11):
        result = _SECRET_PATTERNS[index].sub(
            lambda m: m.group(1) + _REDACTED, result
        )
    for index in (0, 1, 2, 3, 4, 5, 6, 7, 9):
        result = _SECRET_PATTERNS[index].sub(
            lambda m: (m.group(1) if m.lastindex else "") + _REDACTED,
            result,
        )
    return result


def _serialize(request: dict[str, Any]) -> dict[str, Any]:
    """Return a display-safe copy of a stored request."""
    record: dict[str, Any] = {
        "id": redact_secrets(str(request.get("id", ""))),
        "text": redact_secrets(str(request.get("text", ""))),
        "asked_by": redact_secrets(str(request.get("asked_by", ""))),
        "asked_at": redact_secrets(str(request.get("asked_at", ""))),
    }
    for key in ("command", "plan", "task"):
        value = request.get(key)
        if isinstance(value, str):
            record[key] = redact_secrets(value)
    return record


def _relative_time(asked_at: str, now: datetime | None = None) -> str:
    """Return how long ago *asked_at* was, in words."""
    try:
        parsed = datetime.fromisoformat(asked_at.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return asked_at
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    moment = now or datetime.now(UTC)
    seconds = max(0, int((moment - parsed.astimezone(UTC)).total_seconds()))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        minutes = seconds // 60
        unit = "minute" if minutes == 1 else "minutes"
        return f"{minutes} {unit} ago"
    if seconds < 86400:
        hours = seconds // 3600
        unit = "hour" if hours == 1 else "hours"
        return f"{hours} {unit} ago"
    days = seconds // 86400
    unit = "day" if days == 1 else "days"
    return f"{days} {unit} ago"


class _AuditRecorder:
    """Delegate to a real audit log, keeping an append failure instead of raising."""

    def __init__(self, audit_log: Any):
        self._audit_log = audit_log
        self.error: Exception | None = None

    def append_event(self, event_type: str, data: dict[str, Any]) -> Any:
        try:
            return self._audit_log.append_event(event_type, data)
        except Exception as exc:  # noqa: BLE001 - audit failure must not stop the end
            if self.error is None:
                self.error = exc
            return None


def _find_session(mgr: Any, project_root: str, request_id: str) -> Any | None:
    from snodo.infrastructure.operator_requests import DECISION_KEY

    for session in mgr.list_sessions(project_root=project_root):
        decisions = getattr(getattr(session, "checkpoint", None), "decisions", None)
        if not isinstance(decisions, dict):
            continue
        requests = decisions.get(DECISION_KEY)
        if isinstance(requests, dict) and request_id in requests:
            return session
    return None


def _run_list(project_root: str, json_mode: bool) -> int:
    from snodo.cli.json_output import emit_json, schema_name
    from snodo.infrastructure.operator_requests import open_requests
    from snodo.infrastructure.session import SessionManager

    mgr = SessionManager()
    rows = [_serialize(request) for request in open_requests(mgr, project_root)]

    if json_mode:
        return emit_json({
            "schema": schema_name("requests"),
            "ok": True,
            "requests": rows,
        })

    if not rows:
        print("No open requests.")
        return 0

    print(f"{len(rows)} open request(s). {NOTICE}")
    print()
    now = datetime.now(UTC)
    for index, request in enumerate(rows, start=1):
        print(f"[{index}] {request['id']}")
        print(f"    Asked by: {request['asked_by']}")
        print(f"    Since:    {_relative_time(request['asked_at'], now)}")
        print(f"    Text:     {request['text']}")
        if request.get("plan"):
            print(f"    Plan:     {request['plan']}")
        if request.get("task"):
            print(f"    Task:     {request['task']}")
        if request.get("command"):
            print("    Command (run it yourself):")
            print(request["command"])
        print()
    return 0


def _run_done(project_root: str, request_id: str, json_mode: bool) -> int:
    from snodo.cli.json_output import emit_error, emit_json, schema_name
    from snodo.infrastructure.audit import AuditLog
    from snodo.infrastructure.operator_requests import (
        OperatorRequestError,
        end_request,
    )
    from snodo.infrastructure.session import SessionManager

    audit_error: Exception | None = None
    try:
        audit_log = AuditLog(
            str(Path(project_root) / ".snodo" / "audit.log")
        )
    except Exception as exc:  # noqa: BLE001 - ending the request must still work
        audit_log = None
        audit_error = exc
    recorder = _AuditRecorder(audit_log) if audit_log is not None else None
    mgr = SessionManager(audit_log=recorder)
    session = _find_session(mgr, project_root, request_id)
    if session is None:
        message = f"Request not found: {request_id}"
        if json_mode:
            return emit_error("requests", message, 1)
        print(f"Error: {message}", file=sys.stderr)
        return 1
    try:
        end_request(mgr, session.session_id, request_id)
    except OperatorRequestError as exc:
        if json_mode:
            return emit_error("requests", str(exc), 1)
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - an audit failure can surface here
        if _find_session(mgr, project_root, request_id) is not None:
            message = f"Could not end request {request_id}: {exc}"
            if json_mode:
                return emit_error("requests", message, 1)
            print(f"Error: {message}", file=sys.stderr)
            return 1
        audit_error = exc

    try:
        push_pending_events(project_root)
    except Exception:  # noqa: BLE001, S110 — cloud sync must not affect the command
        pass

    if recorder is not None and recorder.error is not None and audit_error is None:
        audit_error = recorder.error

    if json_mode:
        code = emit_json({
            "schema": schema_name("requests"),
            "ok": True,
            "ended": request_id,
        })
    else:
        print(f"Ended request {request_id}.")
        code = 0
    if audit_error is not None:
        print(
            f"Warning: request {request_id} ended, but it could not be "
            f"recorded in the audit log: {audit_error}",
            file=sys.stderr,
        )
    return code


def requests_command(args) -> int:
    """List open requests, or end one with ``--done <id>``."""
    from snodo.cli.json_output import emit_error
    from snodo.infrastructure.paths import require_project_root

    json_mode = bool(getattr(args, "json", False))
    done = getattr(args, "done", None)
    try:
        project_root = require_project_root()
    except SystemExit:
        if json_mode:
            return emit_error("requests", "Not inside a snodo project.", 1)
        raise

    if done is not None:
        return _run_done(project_root, done, json_mode)
    return _run_list(project_root, json_mode)


def register(app: typer.Typer) -> None:
    """Register the top-level ``requests`` command onto app."""

    @app.command()
    def requests(
        done: str | None = typer.Option(
            None, "--done", metavar="ID",
            help="End the request with this id",
        ),
        json_output: bool = typer.Option(
            False, "--json", help="Emit machine-readable JSON",
        ),
    ):
        """Show open requests from agents, or end one with --done <id>."""
        code = requests_command(SimpleNamespace(done=done, json=json_output))
        if code:
            raise typer.Exit(code=code)
