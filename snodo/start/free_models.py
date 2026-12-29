"""Free model providers and the words the getting-started first step uses.

The provider addresses, the one-sentence limits and the short list of names
that are tried first all live in this module, so changing a model name is a
change of one line.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "CLOUD_POINTER",
    "FREE_MODELS_CHOICE",
    "FREE_PROVIDERS",
    "MIN_CONTEXT_WINDOW",
    "NVIDIA_KEY_URL",
    "NVIDIA_LIMITS",
    "NVIDIA_MAKER",
    "NVIDIA_SHORT_LIST",
    "OPENROUTER_KEY_URL",
    "OPENROUTER_LIMITS",
    "OPENROUTER_SHORT_LIST_SIZE",
    "OTHER_PROVIDER_CHOICE",
    "PROBE_TIMEOUT_SECONDS",
    "PROVIDER_ORDER",
    "FreeProvider",
    "config_model_name",
    "fallback_model",
    "get_provider",
    "is_offerable_model",
    "is_non_chat_model",
    "nvidia_list_name",
    "provider_names",
    "short_list_ids",
]

FREE_MODELS_CHOICE = (
    "Free models, with your own free key from NVIDIA or OpenRouter"
)
OTHER_PROVIDER_CHOICE = "My own API key for another provider"

NVIDIA_KEY_URL = "https://build.nvidia.com"
NVIDIA_LIMITS = (
    "NVIDIA offers these models for testing and evaluation, and may record "
    "what you send. A starter project is a good first choice."
)
OPENROUTER_KEY_URL = "https://openrouter.ai/keys"
OPENROUTER_LIMITS = (
    "OpenRouter limits its free models to a number of requests a day, and a "
    "larger task can use that up."
)

#: Names from NVIDIA's model list, in the order they are tried. The maker
#: ``nvidia`` is added in front when the list name has no maker of its own.
NVIDIA_MAKER = "nvidia"
NVIDIA_SHORT_LIST = (
    "nemotron-3.5-super-vl-120b-a12b",
    "nemotron-3.5-lightning-30b-a3b",
)
#: OpenRouter's short list is the first this many free tool-calling models in
#: the provider's own list, in the order the provider lists them.
OPENROUTER_SHORT_LIST_SIZE = 5

#: Seconds a model gets to answer one small probe before it is too slow.
PROBE_TIMEOUT_SECONDS = 20.0
#: Models with an unknown context size or below this many tokens are left out
#: of the list shown when the person can choose another model.
MIN_CONTEXT_WINDOW = 32_000

CLOUD_POINTER = (
    "Your team has a config in snodo cloud? `snodo cloud login`, then "
    "`snodo config pull`."
)


@dataclass(frozen=True)
class FreeProvider:
    """One provider that offers free models to a person with their own key."""

    name: str
    label: str
    key_url: str
    limits: str
    short_list: tuple[str, ...] = ()
    short_list_size: int = 0


FREE_PROVIDERS: dict[str, FreeProvider] = {
    "nvidia": FreeProvider(
        name="nvidia",
        label="NVIDIA",
        key_url=NVIDIA_KEY_URL,
        limits=NVIDIA_LIMITS,
        short_list=NVIDIA_SHORT_LIST,
    ),
    "openrouter": FreeProvider(
        name="openrouter",
        label="OpenRouter",
        key_url=OPENROUTER_KEY_URL,
        limits=OPENROUTER_LIMITS,
        short_list_size=OPENROUTER_SHORT_LIST_SIZE,
    ),
}
PROVIDER_ORDER = ("nvidia", "openrouter")

# Common shorter aliases for the same data.
PROVIDERS = FREE_PROVIDERS
NVIDIA_URL = NVIDIA_KEY_URL
OPENROUTER_URL = OPENROUTER_KEY_URL
NVIDIA_SENTENCE = NVIDIA_LIMITS
OPENROUTER_SENTENCE = OPENROUTER_LIMITS


def provider_names() -> tuple[str, ...]:
    """Return the free providers in the order they are offered."""
    return PROVIDER_ORDER


def get_provider(name: str) -> FreeProvider | None:
    """Return the free provider named *name*, or ``None``."""
    key = str(name or "").strip().lower()
    return FREE_PROVIDERS.get(key)


def nvidia_list_name(short_name: str) -> str:
    """Return NVIDIA's own list name for a short-list model name."""
    value = str(short_name).strip()
    if "/" in value:
        return value
    return f"{NVIDIA_MAKER}/{value}"


def short_list_ids(provider: str) -> tuple[str, ...]:
    """Return the provider-list names in the fixed short list."""
    entry = get_provider(provider)
    if entry is None or not entry.short_list:
        return ()
    if entry.name == "nvidia":
        return tuple(nvidia_list_name(item) for item in entry.short_list)
    return entry.short_list


def config_model_name(provider: str, name: str) -> str:
    """Return the snodo config model name for a provider list name."""
    value = str(name).strip()
    prefix = f"{provider}/"
    if value.startswith(prefix):
        return value
    return f"{prefix}{value}"


def fallback_model(provider: str) -> str | None:
    """Return the config model proposed when the provider list is unreadable."""
    ids = short_list_ids(provider)
    if not ids:
        return None
    return f"{provider}/{ids[0]}"


# Markers of models that cannot do this work even when a context size is
# present: embeddings, rerankers, safety filters, translators and picture
# generators.
_NON_CHAT_MARKERS = (
    "embed",
    "rerank",
    "safety",
    "guard",
    "moderation",
    "translate",
    "clip",
    "flux",
    "diffusion",
    "whisper",
    "text-to-speech",
    "tts",
    "bge-",
    "retriever",
    "imagegen",
    "comfy",
)


def is_non_chat_model(choice: Any) -> bool:
    """Whether a model's name marks it as an embedding or other non-chat model."""
    text = " ".join(
        str(value or "").lower()
        for value in (
            getattr(choice, "id", ""),
            getattr(choice, "name", ""),
            getattr(choice, "model", ""),
        )
    )
    return any(marker in text for marker in _NON_CHAT_MARKERS)


def is_offerable_model(choice: Any) -> bool:
    """Whether *choice* may be shown in the free-model list.

    Models with an unknown context size, below 32,000 tokens, or that are
    clearly not chat models are left out.
    """
    context = getattr(choice, "context_window", 0)
    if isinstance(context, bool) or not isinstance(context, int):
        return False
    if context < MIN_CONTEXT_WINDOW:
        return False
    return not is_non_chat_model(choice)
