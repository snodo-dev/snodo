"""Resolve and translate optional validator reasoning effort."""

from typing import Any, Optional

from snodo.config import ConfigManager
from snodo.infrastructure.reasoning_request import request_parameters


_EFFORT_LEVELS = {"none", "low", "medium", "high", "max"}


def resolve_reasoning_effort(validator: Any, global_value: Any) -> Optional[str]:
    """Prefer the validator override; otherwise use the global validator setting."""
    override = getattr(validator, "reasoning_effort", None)
    return override if override in _EFFORT_LEVELS else (
        global_value if global_value in _EFFORT_LEVELS else None
    )


def provider_request_params(model: str, effort: Optional[str]) -> dict[str, str]:
    """Return LiteLLM request parameters only for routes that support the field."""
    if effort is None:
        return {}
    # The completion is bound to this resolved name. Ask LiteLLM about that
    # name rather than a provider alias that only exists in snodo's config.
    return request_parameters(ConfigManager.resolve_litellm_model(model), effort)
