"""Read-only chat model candidates from the user configuration.

The dashboard's Intent chat runs inside opencode, so only coder models that
run through ``opencode-cli`` can be offered as chat model choices.  This
module projects those configured model strings into opencode's provider/model
pair shape.  It reads the user configuration and returns no credentials,
error text, or file paths.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from snodo.infrastructure.config import load_llm_config

__all__ = [
    "get_chat_models",
    "chat_models",
    "build_chat_models",
    "chat_model_candidates",
    "get_chat_model_candidates",
    "load_chat_models",
]

_OPENCODE_CLI_PREFIX = "opencode-cli/"


def _parse_model(model: str) -> dict[str, str] | None:
    """Return the opencode candidate fields for one model string, or None."""
    if not isinstance(model, str) or not model.startswith(_OPENCODE_CLI_PREFIX):
        return None
    ref = model[len(_OPENCODE_CLI_PREFIX) :]
    provider_id, separator, model_id = ref.partition("/")
    if not separator or not provider_id or not model_id:
        return None
    return {
        "ref": ref,
        "providerID": provider_id,
        "modelID": model_id,
    }


def _empty() -> dict[str, Any]:
    return {"models": [], "default": None}


def get_chat_models(config_dir: str | Path | None = None) -> dict[str, Any]:
    """Return opencode-cli chat model candidates and the default ref.

    ``llm.coder.model`` is considered first, followed by ``llm.coder.models``
    in configuration order.  Duplicate refs collapse to their first entry.
    A missing or unloadable configuration yields an empty list and a null
    default rather than raising or exposing the failure.
    """
    try:
        llm_config = (
            load_llm_config(config_dir=str(config_dir))
            if config_dir is not None
            else load_llm_config()
        )
        coder = getattr(llm_config, "coder", None)
        if coder is None:
            return _empty()

        notes = coder.model_notes()
        ordered = [getattr(coder, "model", None), *coder.model_names()]

        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        default: str | None = None
        default_candidate = _parse_model(getattr(coder, "model", None))
        if default_candidate is not None:
            default = default_candidate["ref"]

        for model in ordered:
            candidate = _parse_model(model)
            if candidate is None:
                continue
            ref = candidate["ref"]
            if ref in seen:
                continue
            seen.add(ref)
            if model in notes:
                candidate["note"] = notes[model]
            models.append(candidate)

        return {"models": models, "default": default}
    except Exception:
        return _empty()


# Alternative names for callers that pair this projection with other helpers.
chat_models = get_chat_models
build_chat_models = get_chat_models
chat_model_candidates = get_chat_models
get_chat_model_candidates = get_chat_models
load_chat_models = get_chat_models
