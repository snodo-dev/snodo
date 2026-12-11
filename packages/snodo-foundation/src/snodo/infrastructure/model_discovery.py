"""Model discovery across configured providers.

FILE: snodo/infrastructure/model_discovery.py

Fetches available models from each provider's models_endpoint.
Per-provider response parsing — Anthropic, OpenRouter, and Google
have different auth and response shapes.

Cached 24h in a simple JSON file under ~/.snodo/.
"""

import json
import logging
import os
import time
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel

from snodo.config import ConfigManager
from snodo.infrastructure.config import ProviderConfig
from snodo.infrastructure import cloud_credentials  # noqa: F401  # register cloud model credentials
from snodo.infrastructure.paths import resolve_home

_logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 24 * 3600


class ModelInfo(BaseModel):
    """A discovered model from a provider's /models endpoint."""
    provider: str
    id: str
    full_string: str   # pass this to the coder/adapter
    display_name: str = ""
    context_window: int = 0


def _resolve_api_key(provider_name: str, pc: ProviderConfig) -> Optional[str]:
    """Resolve the API key with the same precedence as completions.

    Args:
        provider_name: Provider name for logging (e.g. "anthropic").
        pc: ProviderConfig with optional api_key and api_key_env.

    Returns:
        API key string, or None if neither source has one.
    """
    if provider_name == "snodo-cloud":
        key = ConfigManager().get_key_for_model("snodo-cloud/")
    else:
        key = ConfigManager.resolve_provider_key(provider_name, pc)
    if key:
        return key

    if provider_name == "snodo-cloud":
        sources = ["cloud sign-in token", "cloud.api_key setting"]
    else:
        sources = []
        if pc.api_key_env:
            sources.append(f"env:{pc.api_key_env}")
        sources.append("config api_key")
        if pc.api_key_ref:
            sources.append(f"reference:{pc.api_key_ref}")
    if provider_name == "snodo-cloud":
        _logger.warning(
            "Not signed in to snodo cloud (no cloud sign-in token or cloud.api_key setting); "
            "run `snodo cloud login` or `snodo cloud connect` with an API key."
        )
    else:
        _logger.warning(
            "No API key for %s (tried: %s)",
            provider_name,
            ", ".join(reversed(sources)),
        )
    return None


# ------------------------------------------------------------------#
# Per-provider discovery adapters
# ------------------------------------------------------------------#

def _discover_anthropic(pc: ProviderConfig) -> List[ModelInfo]:
    """GET /models with X-Api-Key + anthropic-version headers."""
    import httpx

    api_key = _resolve_api_key("anthropic", pc)
    if not api_key:
        return []

    try:
        resp = httpx.get(
            pc.models_endpoint,
            headers={
                "X-Api-Key": api_key,
                "anthropic-version": "2023-06-01",
            },
            timeout=15.0,
        )
        resp.raise_for_status()
    except Exception as e:
        _logger.warning("Anthropic model discovery failed: %s", e)
        return []

    data = resp.json()
    results = []
    for item in data.get("data", []):
        mid = item.get("id", "")
        if mid:
            results.append(ModelInfo(
                provider="anthropic",
                id=mid,
                full_string=mid,
                display_name=item.get("display_name", mid),
            ))
    return results


def _discover_openrouter(pc: ProviderConfig) -> List[ModelInfo]:
    """GET /models with Bearer auth and preserve LiteLLM-compatible names."""
    import httpx

    api_key = _resolve_api_key("openrouter", pc)
    if not api_key:
        return []

    try:
        resp = httpx.get(
            pc.models_endpoint,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15.0,
        )
        resp.raise_for_status()
    except Exception as e:
        _logger.warning("OpenRouter model discovery failed: %s", e)
        return []

    data = resp.json()
    results = []
    for item in data.get("data", []):
        mid = item.get("id", "")
        if mid:
            context_length = item.get("context_length", 0)
            context_window = (
                context_length
                if isinstance(context_length, int) and not isinstance(context_length, bool)
                else 0
            )
            results.append(ModelInfo(
                provider="openrouter",
                id=mid,
                full_string=f"openrouter/{mid}",
                display_name=item.get("name") or mid,
                context_window=context_window,
            ))
    return results


def _discover_google(pc: ProviderConfig) -> List[ModelInfo]:
    """GET /models?key=KEY. models[].name camelCase, strip "models/" prefix."""
    import httpx

    api_key = _resolve_api_key("google", pc)
    if not api_key:
        return []

    try:
        resp = httpx.get(
            pc.models_endpoint,
            params={"key": api_key},
            timeout=15.0,
        )
        resp.raise_for_status()
    except Exception as e:
        _logger.warning("Google model discovery failed: %s", e)
        return []

    data = resp.json()
    results = []
    for item in data.get("models", []):
        name = item.get("name", "")
        if name:
            # Strip "models/" prefix for a clean id
            clean_id = name.removeprefix("models/")
            results.append(ModelInfo(
                provider="google",
                id=clean_id,
                full_string=f"gemini/{clean_id}",
                display_name=item.get("displayName", clean_id),
                context_window=item.get("inputTokenLimit", 0)
                or item.get("maxInputTokens", 0),
            ))
    return results


def _substitute_account_id(url: str, pc: ProviderConfig) -> str:
    """Replace {account_id} in *url* with pc.account_id or env var."""
    if "{account_id}" not in url:
        return url
    account_id = pc.account_id
    if not account_id and pc.account_id_env:
        account_id = os.environ.get(pc.account_id_env, "")
    return url.replace("{account_id}", account_id)


def _discover_cloudflare(pc: ProviderConfig) -> List[ModelInfo]:
    """GET /models/search?task=text-generation with Bearer auth."""
    import httpx

    api_key = _resolve_api_key("cloudflare", pc)
    if not api_key:
        return []

    endpoint = _substitute_account_id(pc.models_endpoint, pc)

    try:
        resp = httpx.get(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15.0,
        )
        resp.raise_for_status()
    except Exception as e:
        _logger.warning("Cloudflare model discovery failed: %s", e)
        return []

    data = resp.json()
    results = []
    items = data.get("result", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        items = []
    for item in items:
        mid = item.get("name") or item.get("id") or item.get("model_id") or ""
        if mid:
            # CF returns ids already prefixed @cf/. Strip it so we emit
            # openai/@cf/{rest} with exactly one @cf/ segment.
            rest = mid.removeprefix("@cf/")
            results.append(ModelInfo(
                provider="cloudflare",
                id=mid,
                full_string=f"openai/@cf/{rest}",
                display_name=item.get("description") or item.get("display_name", mid),
                context_window=item.get("context_window", 0),
            ))
    return results


def _discover_deepseek(pc: ProviderConfig) -> List[ModelInfo]:
    """GET /models with Bearer auth."""
    import httpx

    api_key = _resolve_api_key("deepseek", pc)
    if not api_key:
        return []

    try:
        resp = httpx.get(
            pc.models_endpoint,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15.0,
        )
        resp.raise_for_status()
    except Exception as e:
        _logger.warning("DeepSeek model discovery failed: %s", e)
        return []

    data = resp.json()
    results = []
    items = data.get("data", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        items = []
    for item in items:
        mid = item.get("id", "")
        if mid:
            results.append(ModelInfo(
                provider="deepseek",
                id=mid,
                full_string=f"deepseek/{mid}",
                display_name=item.get("display_name", mid),
                context_window=item.get("context_window", 0),
            ))
    return results


def _discover_chatgpt_oauth(provider_name: str) -> List[ModelInfo]:
    """List LiteLLM-known ChatGPT models without claiming account availability."""
    import litellm

    results = []
    for full_string, metadata in litellm.model_cost.items():
        if not full_string.startswith("chatgpt/") or not isinstance(metadata, dict):
            continue
        if metadata.get("litellm_provider") != "chatgpt":
            continue
        model_id = full_string.removeprefix("chatgpt/")
        results.append(ModelInfo(
            provider=provider_name,
            id=model_id,
            full_string=f"{provider_name}/{model_id}",
            display_name=model_id,
            context_window=metadata.get("max_input_tokens", 0) or 0,
        ))
    return results


def _discover_openai_compatible(pc: ProviderConfig, provider_name: str = "openai") -> List[ModelInfo]:
    """GET /models with Bearer auth or custom headers, parsing standard OpenAI {"data": [{"id": ...}]}."""
    import httpx

    endpoint = pc.models_endpoint
    if not endpoint and pc.base_url:
        endpoint = pc.base_url.rstrip("/") + "/models"
    if not endpoint and provider_name == "openai":
        endpoint = "https://api.openai.com/v1/models"

    if not endpoint:
        if getattr(pc, "auth", "") == "chatgpt-oauth":
            return _discover_chatgpt_oauth(provider_name)
        _logger.warning("No models_endpoint or base_url for provider %s", provider_name)
        return []

    api_key = None if getattr(pc, "auth", "") == "chatgpt-oauth" else _resolve_api_key(provider_name, pc)
    if provider_name == "snodo-cloud" and not api_key:
        return []

    headers: Dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if pc.extra_headers:
        headers.update(pc.extra_headers)

    try:
        resp = httpx.get(endpoint, headers=headers, timeout=15.0)
        resp.raise_for_status()
    except Exception as e:
        _logger.warning("%s model discovery failed: %s", provider_name, e)
        return []

    data = resp.json()
    results = []
    items = data.get("data", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        items = []

    for item in items:
        if isinstance(item, dict):
            mid = item.get("id", "")
            if mid:
                results.append(ModelInfo(
                    provider=provider_name,
                    id=mid,
                    full_string=f"{provider_name}/{mid}",
                    display_name=item.get("display_name", mid),
                    context_window=item.get("context_window", 0),
                ))
        elif isinstance(item, str):
            results.append(ModelInfo(
                provider=provider_name,
                id=item,
                full_string=f"{provider_name}/{item}",
                display_name=item,
                context_window=0,
            ))
    return results


_DISCOVERY_DISPATCH = {
    "anthropic": _discover_anthropic,
    "openrouter": _discover_openrouter,
    "google": _discover_google,
    "cloudflare": _discover_cloudflare,
    "deepseek": _discover_deepseek,
}


def _cache_path() -> Path:
    return resolve_home() / "model_cache.json"


def _read_cache() -> Optional[List[dict]]:
    cp = _cache_path()
    if not cp.exists():
        return None
    try:
        data = json.loads(cp.read_text())
        age = time.time() - data.get("timestamp", 0)
        if age < _CACHE_TTL_SECONDS:
            return data.get("models", [])
    except Exception as e:
        _logger.debug("Failed to read model discovery cache from %s: %s", cp, e)
    return None


def _write_cache(models: List[dict]) -> None:
    cp = _cache_path()
    cp.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "timestamp": time.time(),
        "models": models,
    }
    cp.write_text(json.dumps(payload, indent=2))


def discover_models(
    providers: Dict[str, ProviderConfig],
    force_refresh: bool = False,
) -> List[ModelInfo]:
    """Discover available models from all configured providers.

    Cached 24h.  On cache miss or *force_refresh*, fetches from every
    provider.  A single provider failure does not block discovery of
    others — its previous cached data is retained if available, otherwise
    it is skipped.

    Args:
        providers: Dict of provider_name → ProviderConfig
        force_refresh: If True, bypass the cache and re-fetch

    Returns:
        List of ModelInfo objects across all providers.
    """
    if not force_refresh:
        cached = _read_cache()
        if cached is not None:
            return [ModelInfo(**m) for m in cached]

    all_models: List[ModelInfo] = []
    failed: List[str] = []

    for name, pc in providers.items():
        discover_fn = _DISCOVERY_DISPATCH.get(name)
        try:
            if discover_fn is not None:
                results = discover_fn(pc)
            else:
                results = _discover_openai_compatible(pc, provider_name=name)
        except Exception as e:
            _logger.warning("Discovery failed for %s: %s", name, e)
            results = []

        if results:
            all_models.extend(results)
        else:
            failed.append(name)

    if not all_models and failed:
        # All providers failed — try returning cached even if stale
        raw = _read_stale_cache()
        if raw:
            return [ModelInfo(**m) for m in raw]

    # Cache whatever we got
    serialized = [m.model_dump() for m in all_models]
    _write_cache(serialized)
    return all_models


def _read_stale_cache() -> Optional[List[dict]]:
    """Read cache even if TTL expired (last-resort fallback)."""
    cp = _cache_path()
    if not cp.exists():
        return None
    try:
        data = json.loads(cp.read_text())
        return data.get("models", [])
    except Exception:
        return None
