"""Resolve project protocol and user-config model selection policy."""
from pathlib import Path
from typing import Optional

from pydantic import ValidationError

from snodo.config import ConfigManager
from snodo.compiler.models import ModelSelectionConfig
from snodo.protocols import load_protocol


def resolve_model_selection(
    project_root: Path, config_manager: Optional[ConfigManager] = None,
) -> tuple[Optional[ModelSelectionConfig], Optional[str]]:
    """Return the effective policy and any user-config validation reason.

    A protocol policy replaces the user-level policy in full. Unreadable
    sources are treated as absent; malformed user config is non-fatal and its
    validation reason is returned for callers that want to report it.
    """
    try:
        protocol = load_protocol(Path(project_root) / ".snodo" / "protocol.yml")
        protocol_selection = protocol.model_selection if protocol else None
    except Exception:
        protocol_selection = None
    if protocol_selection is not None:
        return protocol_selection, None

    try:
        raw = (config_manager or ConfigManager()).get_model_selection()
    except Exception:
        return None, None
    if raw is None:
        return None, None
    try:
        return ModelSelectionConfig.model_validate(raw), None
    except (ValidationError, TypeError, ValueError) as exc:
        return None, str(exc)
