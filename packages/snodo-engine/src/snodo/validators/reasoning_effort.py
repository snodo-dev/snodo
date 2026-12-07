"""Resolve and translate optional validator reasoning effort."""

from typing import Any, Optional


def resolve_reasoning_effort(validator: Any, global_value: Any) -> Optional[str]:
    """Prefer the validator override; otherwise use the global validator setting."""
    override = getattr(validator, "reasoning_effort", None)
    return override if override in {"low", "medium", "high"} else (
        global_value if global_value in {"low", "medium", "high"} else None
    )


def provider_request_params(model: str, effort: Optional[str]) -> dict[str, str]:
    """Return LiteLLM request parameters only for routes that support the field."""
    if effort is None:
        return {}
    try:
        from litellm.utils import get_supported_openai_params

        if "reasoning_effort" in (get_supported_openai_params(model) or []):
            return {"reasoning_effort": effort}
    except Exception:  # noqa: S110 — unsupported routes intentionally omit the parameter
        pass
    return {}
