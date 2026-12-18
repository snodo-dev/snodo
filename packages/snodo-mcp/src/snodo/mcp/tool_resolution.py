"""Resolve the tools a protocol mode offers, without a running server.

FILE: snodo/mcp/tool_resolution.py

The rule that decides which MCP tools a server exposes for a protocol mode
lives here as a pure function so other read-only views (such as the dashboard)
can show the same list the server would give without copying the rule.
"""

from typing import List, Optional, Tuple

from snodo.compiler.models import Protocol
from snodo.mcp.tools import (
    MODE_TOOL_MAP,
    PROJECT_DIAGNOSTIC_TOOLS,
    TOOL_REGISTRY,
    WORK_STARTING_TOOLS,
)

GRANTED = "granted"
ALWAYS = "always"
PAIRED = "paired"


def resolve_tool_names(
    protocol: Protocol, mode_id: str
) -> Optional[List[Tuple[str, str]]]:
    """Return ``(tool_name, origin)`` pairs offered for *mode_id*, in order.

    Returns ``None`` when *mode_id* is not a mode of *protocol*. Each origin
    is one of:

    - ``granted``: named through a capability grant of the mode;
    - ``always``: the validator meta-tool or a read-only project diagnostic;
    - ``paired``: a read-only observer added because its work-starting tool
      is present.

    When a tool qualifies under several origins, the first in that order is
    reported. Unknown grant names and capability expansions absent from the
    tool registry contribute nothing.
    """
    mode = protocol.get_mode(mode_id)
    if mode is None:
        return None

    resolved: dict[str, str] = {}

    def offer(name: str, origin: str) -> None:
        if name in TOOL_REGISTRY and name not in resolved:
            resolved[name] = origin

    for proto_tool in mode.tools:
        for name in MODE_TOOL_MAP.get(proto_tool, []):
            offer(name, GRANTED)

    # Always include validate_task (meta-tool: runs the pre-execute quorum;
    # a pass records the single-use token dispatch consumes).
    offer("validate_task", ALWAYS)

    # Project diagnostics are read-only, like guide, and are available in
    # every mode so an orchestrator can understand the project before acting.
    for name in PROJECT_DIAGNOSTIC_TOOLS:
        offer(name, ALWAYS)

    # The planning surface and the job surface are one surface: a server that
    # can start work must be able to report on it. Enforced after every grant
    # is resolved, so the pairing cannot be broken by a protocol whose modes
    # never say "dispatch". Only read-only observers travel; no mutating tool
    # is granted to a mode that does not hold it.
    for starter, observers in WORK_STARTING_TOOLS.items():
        if starter in resolved:
            for name in observers:
                offer(name, PAIRED)

    return list(resolved.items())
