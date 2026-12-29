"""Resolve the active mode shared by CLI commands.

FILE: snodo/cli/commands/active_mode.py

A cloned project may not have ``.snodo/state.json`` because ``snodo init``
never ran there.  When state names no mode, the protocol's ``initial_mode``
is the mode to use, matching what ``snodo run`` already resolves.
"""

from pathlib import Path

from snodo.protocols import load_protocol


def resolve_active_mode(project_root: str, current_mode: str | None) -> str | None:
    """Return the mode to use for a CLI command.

    The current mode that was read from state wins.  When it is empty, fall
    back to the protocol's ``initial_mode``.  The protocol is not read at all
    when a current mode is present.  Returns None when there is no current
    mode and the protocol cannot be read or names no starting mode.
    """
    if current_mode:
        return current_mode

    protocol_path = Path(project_root) / ".snodo" / "protocol.yml"
    if not protocol_path.is_file():
        return None

    protocol = load_protocol(protocol_path)
    initial_mode = getattr(protocol, "initial_mode", None) if protocol else None
    return initial_mode or None
