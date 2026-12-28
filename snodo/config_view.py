"""Read-only, allowlisted projection of the user configuration.

This module is shared by the web and terminal dashboards without importing
either package. It copies only named, non-secret settings into a fresh
dictionary; the rest of the user config (provider keys, credentials, cloud
tokens, notification targets, endpoints and integration addresses) is never
read into the result.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from snodo.compiler.models import ModelSelectionConfig
from snodo.config import ConfigManager
from snodo.infrastructure.config import CoderConfig, ValidatorConfig, load_llm_config

__all__ = ["get_config_view"]

CONFIG_UNAVAILABLE_REASON = "User configuration is unavailable."


def _unavailable() -> dict[str, Any]:
    return {"available": False, "reason": CONFIG_UNAVAILABLE_REASON}


def _pick(source: Any, name: str, default: Any) -> Any:
    value = getattr(source, name, default)
    return default if value is None else value


def get_config_view(config_dir: Optional[Path] = None) -> dict[str, Any]:
    """Return the allowlisted view of the user config with defaults filled in.

    Raises nothing: an unreadable or invalid user config yields a fixed generic
    unavailable result that carries no exception text or file contents.
    """
    try:
        manager = ConfigManager(config_dir=config_dir) if config_dir is not None else ConfigManager()
        raw_config = manager.load()
        if not isinstance(raw_config, dict):
            return _unavailable()
        raw_selection = manager.get_model_selection()
        if raw_selection is None and raw_config.get("model_selection") is not None:
            return _unavailable()

        selection_view: dict[str, Any] = {"configured": False}
        if raw_selection is not None:
            selection = ModelSelectionConfig.model_validate(raw_selection)
            selection_view = {
                "configured": True,
                "selector": selection.selector,
                "objective": selection.objective,
                "applied_to": list(selection.applied_to),
                "scorer": selection.scorer,
                "model": selection.model,
                "temperature": selection.temperature,
                "min_share": selection.min_share,
                "evidence_window_hours": selection.evidence_window_hours,
            }

        llm_config = (
            load_llm_config(config_dir=str(config_dir))
            if config_dir is not None
            else load_llm_config()
        )
        coder_defaults = CoderConfig()
        validator_defaults = ValidatorConfig()
        coder_config = getattr(llm_config, "coder", coder_defaults)
        validator_config = getattr(llm_config, "validator", validator_defaults)

        coder_view = {
            "max_tool_turns": _pick(
                coder_config, "max_tool_turns", coder_defaults.max_tool_turns
            ),
            "timeout_seconds": _pick(
                coder_config, "timeout_seconds", coder_defaults.timeout_seconds
            ),
            "silence_timeout_seconds": _pick(
                coder_config,
                "silence_timeout_seconds",
                coder_defaults.silence_timeout_seconds,
            ),
        }
        validator_view = {
            "max_tool_turns": _pick(
                validator_config,
                "max_tool_turns",
                validator_defaults.max_tool_turns,
            ),
        }
        return {
            "available": True,
            "model_selection": selection_view,
            "llm": {
                "coder": coder_view,
                "validator": validator_view,
            },
        }
    except Exception:
        return _unavailable()
