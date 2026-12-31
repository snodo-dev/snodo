"""Requests from an orchestrator to the person, kept with the session.

FILE: snodo/infrastructure/operator_requests.py

An orchestrator that runs for hours sometimes needs a person: a release, a
login, a decision about the plan. These requests are plain text from an agent.
They are not decisions, they are never signed, they grant no permission and
they never run on their own. They live in the session checkpoint under the
decision key ``operator_requests`` through ``SessionManager.update_decision``,
so adding or ending one writes the ordinary ``session_decision_updated`` audit
event and reaches the cloud under ``cloud.sync_enabled``.

The operator approved this feature on 2026-12-31 (ADR 083). Tools, commands
and screens follow in a later wave; this module is only the store.
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

#: The session checkpoint decision key that holds the request map.
DECISION_KEY = "operator_requests"

#: Limits from ADR 083.
MAX_TEXT_CHARS = 500
MAX_COMMAND_CHARS = 300
MAX_ASKED_BY_CHARS = 120
MAX_OPEN_REQUESTS = 20
MAX_AGE_DAYS = 7
COMMAND_PREFIX = "snodo "
REQUEST_ID_PREFIX = "req_"

_REFERENCE_RE = re.compile(r"[A-Za-z0-9._-]{1,120}")


class OperatorRequestError(ValueError):
    """A request cannot be accepted or ended."""


def _has_control_characters(value: str) -> bool:
    """True when *value* contains a control or otherwise non-printable character.

    C0/C1 controls (including ESC and newlines), DEL, and Unicode format and
    line/paragraph separators are all refused so terminal escape sequences and
    hidden steering text cannot ride along in a field that a screen will draw.
    """
    for char in value:
        if not char.isprintable() or unicodedata.category(char).startswith("C"):
            return True
    return False


def _validate_text(text: Any) -> str:
    if not isinstance(text, str):
        raise OperatorRequestError("text must be a string")
    if _has_control_characters(text):
        raise OperatorRequestError("text must not contain control characters")
    if not text.strip():
        raise OperatorRequestError("text must be 1 to 500 characters")
    if len(text) > MAX_TEXT_CHARS:
        raise OperatorRequestError(
            f"text must be at most {MAX_TEXT_CHARS} characters"
        )
    return text


def _validate_asked_by(asked_by: Any) -> str:
    if not isinstance(asked_by, str):
        raise OperatorRequestError("asked_by must be a string")
    if _has_control_characters(asked_by):
        raise OperatorRequestError(
            "asked_by must not contain control characters"
        )
    if not asked_by.strip() or len(asked_by) > MAX_ASKED_BY_CHARS:
        raise OperatorRequestError(
            f"asked_by must be 1 to {MAX_ASKED_BY_CHARS} characters"
        )
    return asked_by


_UNSAFE_CHAR_REASONS = {
    ";": "command must not contain ';' or start a second command",
    "&": "command must not contain '&' or start a second command",
    "|": "command must not contain '|' or pipe to a second command",
    "<": "command must not redirect input from a file",
    ">": "command must not redirect output to a file",
    "`": "command must not use backticks or command substitution",
    "$": "command must not use shell variables or command substitution",
    "(": "command must not use shell grouping or command substitution",
    ")": "command must not use shell grouping or command substitution",
    "{": "command must not use shell grouping or expansion",
    "}": "command must not use shell grouping or expansion",
    "\\": "command must not use backslash escapes",
    "!": (
        "command must not use '!' because the shell can replace it with an "
        "earlier command from history"
    ),
}
_QUOTED_UNSAFE = set(";&|<>`$(){}")
_UNQUOTED_UNSAFE = set(_UNSAFE_CHAR_REASONS)


def _check_shell_syntax(command: str) -> None:
    """Refuse anything a shell could read as more than one simple command.

    Only plain words, spaces and balanced single or double quotes are allowed.
    The usual shell spellings for a second command, command output inside the
    command, shell variables and file redirection are all refused, including
    when they appear inside quotes. Backslash and PowerShell call or splat
    characters are refused too, so sh, bash, zsh and PowerShell all agree.
    """
    quote: str | None = None
    tokens: list[str] = []
    token: list[str] = []
    token_started = False

    for char in command:
        if quote is not None:
            if char == quote:
                quote = None
            elif char == "\\":
                raise OperatorRequestError(_UNSAFE_CHAR_REASONS[char])
            elif char == "!" and quote == '"':
                raise OperatorRequestError(_UNSAFE_CHAR_REASONS[char])
            elif char in _QUOTED_UNSAFE:
                raise OperatorRequestError(_UNSAFE_CHAR_REASONS[char])
            token.append(char)
            continue

        if char in ("'", '"'):
            quote = char
            token_started = True
        elif char == " ":
            if token_started:
                tokens.append("".join(token))
                token = []
                token_started = False
        elif char == "@":
            raise OperatorRequestError(
                "command must not use '@' for shell variables or splatting"
            )
        elif char in _UNQUOTED_UNSAFE:
            raise OperatorRequestError(_UNSAFE_CHAR_REASONS[char])
        else:
            token.append(char)
            token_started = True

    if quote is not None:
        raise OperatorRequestError("command must close every quote")
    if token_started:
        tokens.append("".join(token))
    if not tokens or tokens[0] != "snodo":
        raise OperatorRequestError("command must start with 'snodo '")


def _validate_command(command: Any) -> str:
    if not isinstance(command, str):
        raise OperatorRequestError("command must be a string")
    if _has_control_characters(command):
        raise OperatorRequestError(
            "command must be one line without control characters"
        )
    if len(command) > MAX_COMMAND_CHARS:
        raise OperatorRequestError(
            f"command must be at most {MAX_COMMAND_CHARS} characters"
        )
    if not command.startswith(COMMAND_PREFIX):
        raise OperatorRequestError("command must start with 'snodo '")
    _check_shell_syntax(command)
    return command


def _validate_reference(field: str, value: Any) -> str:
    if not isinstance(value, str):
        raise OperatorRequestError(f"{field} must be a string")
    if _has_control_characters(value):
        raise OperatorRequestError(f"{field} must not contain control characters")
    if _REFERENCE_RE.fullmatch(value) is None:
        raise OperatorRequestError(
            f"{field} must be 1-120 letters, digits, dots, dashes or underscores"
        )
    return value


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _timestamp(value: datetime) -> str:
    return _utc(value).isoformat()


def _parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _session_id(session: Any) -> str:
    if isinstance(session, str):
        return session
    session_id = getattr(session, "session_id", None)
    if isinstance(session_id, str) and session_id:
        return session_id
    raise OperatorRequestError("session must be a session id or session state")


def _requests_of(session: Any) -> dict[str, dict[str, Any]]:
    decisions = getattr(getattr(session, "checkpoint", None), "decisions", None)
    if not isinstance(decisions, dict):
        return {}
    value = decisions.get(DECISION_KEY)
    if not isinstance(value, dict):
        return {}
    return {
        request_id: request
        for request_id, request in value.items()
        if isinstance(request_id, str) and isinstance(request, dict)
    }


def _open_from_sessions(
    sessions: list[Any], now: datetime,
) -> list[dict[str, Any]]:
    """Collect unexpired requests of *sessions*, oldest first."""
    cutoff = _utc(now) - timedelta(days=MAX_AGE_DAYS)
    rows: list[tuple[datetime, str, dict[str, Any]]] = []
    for session in sessions:
        for key, request in _requests_of(session).items():
            asked_at = _parse_timestamp(request.get("asked_at"))
            if asked_at is None or asked_at < cutoff:
                continue
            request_id = request.get("id")
            if not isinstance(request_id, str) or not request_id.startswith(
                REQUEST_ID_PREFIX
            ):
                request_id = key
            if not request_id.startswith(REQUEST_ID_PREFIX):
                continue
            rows.append((asked_at, request_id, request))
    rows.sort(key=lambda row: (row[0], row[1]))
    return [_given_request(request) for _, _, request in rows]


def _given_request(request: dict[str, Any]) -> dict[str, Any]:
    """Return *request* as a reader sees it, dropping an unsafe command."""
    if "command" not in request:
        return request
    try:
        _validate_command(request.get("command"))
    except OperatorRequestError:
        without_command = dict(request)
        without_command.pop("command", None)
        return without_command
    return request


def add_request(
    session_manager: Any,
    session: Any,
    text: str,
    asked_by: str,
    command: str | None = None,
    plan: str | None = None,
    task: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Add one open request to a session's checkpoint and return it.

    ``session`` may be a session id or a ``SessionState``. Adding writes one
    ``session_decision_updated`` event through ``update_decision``. The
    project-wide open limit and the field rules are enforced before the write.
    """
    sid = _session_id(session)
    session_state = session_manager.load_session(sid)

    validated_text = _validate_text(text)
    validated_asked_by = _validate_asked_by(asked_by)
    validated_command = (
        _validate_command(command) if command is not None else None
    )
    validated_plan = _validate_reference("plan", plan) if plan is not None else None
    validated_task = _validate_reference("task", task) if task is not None else None

    moment = _utc(now)
    live_sessions = [
        live
        for live in session_manager.list_sessions()
        if live.project_id == session_state.project_id
    ]
    open_now = _open_from_sessions(live_sessions, moment)
    if len(open_now) >= MAX_OPEN_REQUESTS:
        raise OperatorRequestError(
            f"At most {MAX_OPEN_REQUESTS} requests of a project may be open; "
            "end one first"
        )

    current = _requests_of(session_state)
    while True:
        request_id = REQUEST_ID_PREFIX + secrets.token_hex(6)
        if request_id not in current:
            break
    record: dict[str, Any] = {
        "id": request_id,
        "text": validated_text,
        "asked_by": validated_asked_by,
        "asked_at": _timestamp(moment),
    }
    if validated_command is not None:
        record["command"] = validated_command
    if validated_plan is not None:
        record["plan"] = validated_plan
    if validated_task is not None:
        record["task"] = validated_task

    updated = dict(current)
    updated[request_id] = record
    session_manager.update_decision(sid, DECISION_KEY, updated)
    return record


def end_request(
    session_manager: Any,
    session: Any,
    request_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """End one request by its id, removing it from the session checkpoint.

    End writes one ``session_decision_updated`` event through
    ``update_decision``; the removed entry is named and its content is not
    repeated in the removed list. Returns the ended request record.
    """
    del now  # accepted for symmetry with add_request; expiry does not hide a
    # request that the person still needs to take back or close.
    sid = _session_id(session)
    if not isinstance(request_id, str) or not request_id.startswith(
        REQUEST_ID_PREFIX
    ):
        raise OperatorRequestError(
            f"request id must start with {REQUEST_ID_PREFIX!r}"
        )
    session_state = session_manager.load_session(sid)
    current = _requests_of(session_state)
    if request_id not in current:
        raise OperatorRequestError(f"Request not found: {request_id}")
    ended = current[request_id]
    updated = {
        key: value for key, value in current.items() if key != request_id
    }
    session_manager.update_decision(sid, DECISION_KEY, updated)
    return ended


def open_requests(
    session_manager: Any,
    project_root: str,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return all unexpired open requests of a project from its live sessions.

    Requests older than seven days are left out. The list is ordered oldest
    first by ``asked_at``.
    """
    live_sessions = session_manager.list_sessions(project_root=str(project_root))
    return _open_from_sessions(live_sessions, _utc(now))

