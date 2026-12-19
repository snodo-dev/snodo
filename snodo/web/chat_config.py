"""Generated opencode configuration for the dashboard orchestrator chat.

The dashboard chat runs one private opencode server per project. This module
owns the mapping serialized into ``OPENCODE_CONFIG_CONTENT`` for that process:
the snodo producer MCP server for the project, the shared task confinement with
shell commands set to ask, and an optional default model. The snodo server entry
offers its tools as ordinary named tools (``codemode`` false), allows a long
execution timeout of thirty minutes, and passes only ``SNODO_CHAT_ASK=1`` in its
environment. No credentials, other environment values or paths other than the
caller's project root are included.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from snodo.coders import opencode_cli_adapter

#: Local MCP server entry name and command confirmed against opencode 2.x.
_MCP_SERVER_NAME = "snodo"
_PRODUCER_COMMAND = ("snodo", "serve", "--mode", "producer")
#: Longest snodo tool call permitted in the chat, in milliseconds (30 minutes).
_TOOL_EXECUTION_TIMEOUT_MS = 1_800_000


def _permission() -> dict[str, Any]:
    """Return the permission block: shared edit confinement, bash ask, no question tool.

    opencode 2.x gives the page no way to answer its built-in question tool, so
    the agent asks in plain chat instead.
    """
    confinement = opencode_cli_adapter.OPENCODE_TASK_CONFINEMENT
    return {**dict(confinement["permission"]), "bash": "ask", "question": "deny"}


def _tools() -> dict[str, Any]:
    """Return a fresh copy of the shared tool confinement values."""
    confinement = opencode_cli_adapter.OPENCODE_TASK_CONFINEMENT
    return dict(confinement["tools"])


def build_chat_config(
    project_root: str | Path,
    model: str | None = None,
) -> dict[str, Any]:
    """Return a fresh OPENCODE_CONFIG_CONTENT mapping for one chat process."""
    config: dict[str, Any] = {
        "mcp": {
            "servers": {
                _MCP_SERVER_NAME: {
                    "type": "local",
                    "command": list(_PRODUCER_COMMAND),
                    "cwd": str(project_root),
                    "codemode": False,
                    "timeout": {"execution": _TOOL_EXECUTION_TIMEOUT_MS},
                    "environment": {"SNODO_CHAT_ASK": "1"},
                },
            },
        },
        "permission": _permission(),
        "tools": _tools(),
    }
    if model:
        config["model"] = model
    return config


def chat_config_json(
    project_root: str | Path,
    model: str | None = None,
) -> str:
    """Return the JSON text for the OPENCODE_CONFIG_CONTENT variable."""
    return json.dumps(build_chat_config(project_root, model))


# Common alternative name for callers that pair the JSON helper with the builder.
build_chat_config_json = chat_config_json
