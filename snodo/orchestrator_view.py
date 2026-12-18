"""Read-only description of an orchestrator's tools and the opencode launch.

This module is a neutral, dashboard-safe projection: it reads one project's
protocol file and the shared static launch and tool-resolution code, starts no
process, resolves no credentials and reads no environment variables. The
result is an allowlisted mapping that never contains environment values,
absolute paths, process output or exception text.

Contract notes for the seams this module depends on:

- The launch commands come from ``snodo.coders.opencode_cli_adapter``'s
  per-major static builders. They describe how a *task coder* is launched
  today; ADR 068 leaves an orchestrator launch undecided, so this projection
  is labelled proposed and illustrative.
- Tool origins and order come from
  ``snodo.mcp.tool_resolution.resolve_tool_names``. Only the one tool needing
  a plain-language note is listed in ``_TOOL_NOTES``; keep that allowlist in
  step with the registry description when the rule changes.
- Later tickets serve this mapping at ``GET /api/orchestrator``. Keep the key
  names here stable for that contract.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any

from snodo.coders import opencode_cli_adapter
from snodo.mcp.tool_resolution import resolve_tool_names
from snodo.protocol_validation import validate_protocol
from snodo.protocols import load_protocol

_LABEL = (
    "Proposed and illustrative. ADR 068 is Proposed; snodo does not launch "
    "an orchestrator agent today."
)
_LAUNCH_SCOPE = "How a task coder is launched today; shown for reference."
_ERROR = "Protocol file is invalid or unreadable."
_PLACEHOLDERS = ("<prompt>", "<project root>", "<model>")
_TOOL_NOTES: dict[str, str | None] = {
    "validate_task": (
        "Runs the pre-execute validators and records a single-use token."
    ),
}
_LAUNCH_NOTES = [
    "Snodo configures no MCP server for opencode today.",
    "The confinement is applied per process to opencode task runs through OPENCODE_CONFIG_CONTENT.",
]


def _plain(value: Any) -> Any:
    """Return an independent plain copy with mapping proxies removed."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _launch() -> dict[str, Any]:
    """Project the shared opencode launch contract without running it."""
    commands = {
        str(major): list(adapter.build_launch_argv(*_PLACEHOLDERS))
        for major, adapter in opencode_cli_adapter.OPENCODE_CLI_ADAPTERS.items()
    }
    return {
        "scope": _LAUNCH_SCOPE,
        "program": "opencode",
        "commands": commands,
        "confinement": _plain(opencode_cli_adapter.OPENCODE_TASK_CONFINEMENT),
        "environment_variables": ["OPENCODE_CONFIG_CONTENT"],
        "notes": list(_LAUNCH_NOTES),
    }


def _error() -> dict[str, str]:
    """Return the generic error mapping; kept separate so no detail can leak."""
    return {"error": _ERROR}


def orchestrator_view(project_root: str | Path) -> dict[str, Any]:
    """Return the allowlisted orchestrator description, or a generic error."""
    try:
        path = Path(project_root) / ".snodo" / "protocol.yml"
        path.read_bytes()
    except Exception:
        return _error()

    sink = StringIO()
    try:
        with redirect_stdout(sink), redirect_stderr(sink):
            if validate_protocol(path):
                return _error()
            protocol = load_protocol(path)
    except Exception:
        return _error()
    if protocol is None:
        return _error()

    try:
        mode_id = protocol.initial_mode
        resolved = resolve_tool_names(protocol, mode_id)
        tools = [
            {"name": name, "origin": origin, "note": _TOOL_NOTES.get(name)}
            for name, origin in (resolved or [])
        ]
        return {
            "label": _LABEL,
            "mode": {"id": mode_id, "found": resolved is not None},
            "tools": tools,
            "launch": _launch(),
        }
    except Exception:
        return _error()
