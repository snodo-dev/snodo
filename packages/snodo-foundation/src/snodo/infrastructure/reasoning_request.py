"""Build optional LiteLLM reasoning-effort request parameters."""

import sys
from typing import Optional


# A process is one snodo run for this diagnostic. Keep the model names separate
# so two unsupported models each produce their own plain sentence.
_warned_models: set[str] = set()


def _warn_without_reasoning_effort(model: str) -> None:
    """Tell the operator once that a model request will omit the level."""
    if model in _warned_models:
        return
    _warned_models.add(model)
    print(
        f"Model {model} does not support reasoning effort; sending the request without it.",
        file=sys.stderr,
    )


def request_parameters(model: str, effort: Optional[str]) -> dict[str, str]:
    """Return request parameters for *model* and an optional reasoning *effort*.

    LiteLLM must inspect the routing name used for the completion, not a
    user-defined provider alias. The engine resolves that name before calling
    this shared helper; other callers can do the same with their model binder.
    An unset effort returns immediately, leaving the request untouched.
    """
    if effort is None:
        return {}
    try:
        from litellm.utils import get_supported_openai_params

        if "reasoning_effort" in (get_supported_openai_params(model) or []):
            return {"reasoning_effort": effort}
    except Exception:  # noqa: S110 — unsupported routes intentionally omit the parameter
        pass
    _warn_without_reasoning_effort(model)
    return {}
