"""Read integration targets declared by a project's protocol."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from snodo.protocols import load_protocol


def load_integration_targets(
    project_root: str | Path, category: str
) -> list[dict[str, Any]]:
    """Return protocol targets for *category* as dispatcher-ready mappings.

    This reads only the project protocol. Credentials are intentionally not
    resolved here; plugins remain responsible for their own credential sources.
    """
    protocol_path = Path(project_root) / ".snodo" / "protocol.yml"
    protocol = load_protocol(protocol_path)
    if protocol is None:
        raise ValueError(f"Unable to load protocol file: {protocol_path}")

    targets: list[dict[str, Any]] = []
    for target in protocol.integrations:
        if target.category != category:
            continue
        identity = f"{target.plugin}:{target.name}"
        settings = deepcopy(target.settings)
        settings["tracker"] = target.plugin
        settings["tracker_identity"] = identity
        targets.append(
            {
                "plugin": target.plugin,
                "name": target.name,
                "enabled": target.enabled,
                "identity": identity,
                "settings": settings,
            }
        )
    return targets
