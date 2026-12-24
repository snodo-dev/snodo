"""Model pricing / capability catalog from models.dev.

FILE: snodo/infrastructure/model_catalog.py

Fetches and caches models.dev/catalog.json for per-model pricing,
context window, and capability metadata.  Fallback: litellm.model_cost
then "unknown".

Lookup normalises snodo model strings to catalog keys:
  <block>/<id>                -> providers[<catalog_provider>].models["<id>"]
                                 The configured provider's own prefix is
                                 stripped, and the block's ``catalog_provider``
                                 names the catalog key (defaulting to the block
                                 name so every existing configuration keeps
                                 working unchanged).
  gemini/X                    -> providers.google.models["X"]
                                 (google's prefix differs from its block name)
  openai/@cf/<rest>           -> providers.cloudflare.models["@cf/<rest>"]
                                 (only "openai/" is snodo's prefix; "@cf/" is
                                 part of the model id, so it is kept)
  claude-{X} (bare)           -> providers.anthropic.models["claude-{X}"]

Every result carries the unit its numbers were published in:
  ``cost_unit`` is ``"per_1m"`` for models.dev (dollars per million tokens)
  and ``"per_token"`` for the litellm fallback (``input_cost_per_token``).
  ``found`` distinguishes a model that resolved (but publishes no price)
  from one that did not resolve at all.
"""

import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

from snodo.config import ConfigManager
from snodo.infrastructure.paths import resolve_home

_logger = logging.getLogger(__name__)

_CATALOG_URL = "https://models.dev/catalog.json"
_CACHE_FILE = "models_dev_catalog.json"
_CACHE_TTL = 24 * 3600


def _cache_path() -> Path:
    return resolve_home() / _CACHE_FILE


def _fetch_catalog() -> Optional[dict]:
    """Fetch catalog from models.dev, returns parsed JSON or None."""
    import httpx
    try:
        resp = httpx.get(_CATALOG_URL, timeout=30.0)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        _logger.warning("Failed to fetch catalog from models.dev: %s", e)
        return None


# In-process copy of the parsed cache file, keyed by path and validated against
# the file's mtime and size. The catalog is megabytes of JSON and ``lookup`` is
# called once per priced model call, so re-parsing it on every call turned a
# history scan of ~100k calls into an hour-long stall.
_MEM_CACHE: dict[str, tuple[tuple[int, int], float, Optional[dict]]] = {}


def _read_cached() -> Optional[dict]:
    cp = _cache_path()
    try:
        st = cp.stat()
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    try:
        hit = _MEM_CACHE.get(str(cp))
        if hit is not None and hit[0] == stamp:
            fetched_at, catalog = hit[1], hit[2]
        else:
            data = json.loads(cp.read_text())
            fetched_at, catalog = data.get("fetched_at", 0), data.get("catalog")
            _MEM_CACHE[str(cp)] = (stamp, fetched_at, catalog)
        if time.time() - fetched_at < _CACHE_TTL:
            return catalog
    except Exception as e:
        _logger.debug("Failed to read cached catalog from %s: %s", cp, e)
    return None


def _write_cache(catalog: dict) -> None:
    cp = _cache_path()
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps({"fetched_at": time.time(), "catalog": catalog}, indent=2))


def get_cached_catalog() -> Optional[dict]:
    """Return the cached catalog, fresh or stale, without network access.

    Dashboard readers must never wait on a fetch.  Returns None when there is
    no usable cache file (missing, unreadable, invalid JSON, or no catalog).
    """
    cp = _cache_path()
    try:
        st = cp.stat()
    except OSError:
        return None
    stamp = (st.st_mtime_ns, st.st_size)
    try:
        hit = _MEM_CACHE.get(str(cp))
        if hit is not None and hit[0] == stamp:
            catalog = hit[2]
        else:
            data = json.loads(cp.read_text())
            fetched_at, catalog = data.get("fetched_at", 0), data.get("catalog")
            _MEM_CACHE[str(cp)] = (stamp, fetched_at, catalog)
        return catalog if isinstance(catalog, dict) else None
    except Exception as e:
        _logger.debug("Failed to read cached catalog from %s: %s", cp, e)
        return None


def get_catalog() -> Optional[dict]:
    """Return the catalog dict (cached or fresh), or None on failure."""
    cached = _read_cached()
    if cached is not None:
        return cached
    fresh = _fetch_catalog()
    if fresh is not None:
        _write_cache(fresh)
        return fresh
    # Stale cache as last resort
    cp = _cache_path()
    if cp.exists():
        try:
            return json.loads(cp.read_text()).get("catalog")
        except Exception as e:
            _logger.debug("Failed to read stale cached catalog from %s: %s", cp, e)
    return None


def _normalise(model: str) -> tuple[Optional[str], Optional[str]]:
    """Return (catalog_provider, model_id) or (None, None).

    Normalizes snodo model strings for catalog.providers[provider].models[model_id].

    The configured provider's own prefix is stripped to get the model_id —
    ``ollama/deepseek-v4-flash:0731`` -> ``deepseek-v4-flash:0731`` — and the
    block's ``catalog_provider`` (defaulting to the block name) names the
    catalog key, because the two are different vocabularies: the catalog
    carries 213 providers and the operator is free to name their block
    anything. The three special cases below exist only because their prefixes
    differ from their block names (cloudflare's ``openai/@cf/``, google's
    ``gemini/``); stripping the provider's own prefix is the general rule.
    """
    if not model:
        return None, None

    provider = ConfigManager._provider_for_model(model)
    if not provider:
        return None, None

    # The catalog provider key: the block's catalog_provider when set,
    # otherwise the block name itself (every existing config keeps working).
    pc = ConfigManager().get_providers().get(provider)
    catalog_provider = (getattr(pc, "catalog_provider", "") or provider) if pc else provider

    # Strip the provider/path prefix to get the model_id
    model_lower = model.lower()

    if provider == "cloudflare":
        # openai/@cf/google/gemma-4-26b-a4b-it -> @cf/google/gemma-4-26b-a4b-it
        # only "openai/" is snodo's prefix; "@cf/" is part of the model id
        # (the catalog key is "@cf/google/gemma-4-26b-a4b-it").
        prefix = "openai/"
        if model_lower.startswith(prefix):
            return catalog_provider, model[len(prefix):]
        return catalog_provider, model

    if provider == "google":
        # gemini/gemini-2.0-flash-exp -> gemini-2.0-flash-exp
        prefix = "gemini/"
        if model_lower.startswith(prefix):
            return catalog_provider, model[len(prefix):]
        return catalog_provider, model

    if provider == "deepseek":
        # deepseek/deepseek-v4-flash -> deepseek-v4-flash
        prefix = "deepseek/"
        if model_lower.startswith(prefix):
            return catalog_provider, model[len(prefix):]
        return catalog_provider, model

    # General rule: strip the configured provider's own prefix. A model id
    # containing a colon or a slash (e.g. "deepseek-v4-flash:0731") survives
    # untouched — only the leading "<block>/" is removed.
    prefix = f"{provider}/"
    if model_lower.startswith(prefix):
        return catalog_provider, model[len(prefix):]

    # anthropic, openai: bare model string like "claude-sonnet-4-20250514"
    return catalog_provider, model


def _resolve_catalog_entry(model: str) -> Optional[dict[str, Any]]:
    """Resolve *model* to its catalog entry, including untagged-version retry."""
    provider, model_id = _normalise(model)
    if not provider or not model_id:
        return None

    catalog = get_catalog()
    if not catalog:
        return None

    provider_data = catalog.get("providers", {}).get(provider, {})
    model_data = provider_data.get("models", {}).get(model_id, {})
    if not model_data and ":" in model_id:
        untagged = model_id.split(":", 1)[0]
        model_data = provider_data.get("models", {}).get(untagged, {})
    return model_data or None


def describe(model: str) -> Optional[str]:
    """Return a compact human-readable catalog description for *model*.

    Returns ``None`` when the catalog or model entry is unavailable. This
    function is deliberately best-effort and never lets catalog failures escape.
    """
    try:
        entry = _resolve_catalog_entry(model)
        if not entry:
            return None

        parts = [str(entry.get("name") or model)]
        for field in ("description", "family"):
            value = entry.get(field)
            if value:
                parts.append(str(value))
        if entry.get("open_weights") is True:
            parts.append("open weights")
        limits = entry.get("limit")
        if isinstance(limits, dict) and limits.get("context") is not None:
            parts.append(f"context {limits['context']}")
        if entry.get("reasoning") is True:
            parts.append("reasoning")
        if entry.get("tool_call") is True:
            parts.append("tool use")
        cost = entry.get("cost")
        if isinstance(cost, dict):
            if cost.get("input") is not None:
                parts.append(f"input ${cost['input']}/1M tokens")
            if cost.get("output") is not None:
                parts.append(f"output ${cost['output']}/1M tokens")
        if entry.get("release_date"):
            parts.append(f"released {entry['release_date']}")
        line = " — ".join(" ".join(part.split()) for part in parts if part)
        return line.replace("\n", " ")[:400]
    except Exception as exc:
        _logger.debug("Failed to describe model %s from catalog: %s", model, exc)
        return None


def lookup(model: str) -> dict[str, Any]:
    """Look up model metadata: input_cost, output_cost, context, tool_call, reasoning.

    Returns a dict with all keys present (fallback values for missing keys).

    ``found`` is True only when the model resolved in the catalog (or litellm)
    and its metadata was read from there.  ``cost_unit`` is ``"per_1m"`` when
    the cost numbers are dollars per million tokens (models.dev) and
    ``"per_token"`` when they are dollars per token (litellm fallback).
    """
    result: dict[str, Any] = {
        "input_cost": "unknown",
        "output_cost": "unknown",
        "context": 0,
        "tool_call": False,
        "reasoning": False,
        "found": False,
        "cost_unit": "per_1m",
    }

    model_data = _resolve_catalog_entry(model)
    if not model_data:
        return _litellm_fallback(model, result)

    result["found"] = True

    cost = model_data.get("cost", {})
    if isinstance(cost, dict):
        inp = cost.get("input")
        outp = cost.get("output")
        if inp is not None:
            result["input_cost"] = inp
        if outp is not None:
            result["output_cost"] = outp

    limits = model_data.get("limit", {})
    if isinstance(limits, dict):
        ctx = limits.get("context")
        if ctx is not None:
            result["context"] = int(ctx)

    if model_data.get("tool_call"):
        result["tool_call"] = True
    if model_data.get("reasoning"):
        result["reasoning"] = True

    return result


def _litellm_fallback(model: str, result: dict) -> dict:
    """Fall back to litellm.model_cost for pricing."""
    try:
        import litellm
        # litellm prints a 'Provider List' banner to stdout whenever it cannot
        # name a provider. Snodo asks it about models it deliberately routes
        # itself, so that is the normal case, not an error worth printing.
        litellm.suppress_debug_info = True
        info = litellm.model_cost.get(model)
        if info:
            inp = info.get("input_cost_per_token")
            outp = info.get("output_cost_per_token")
            if inp is not None:
                result["input_cost"] = inp
            if outp is not None:
                result["output_cost"] = outp
            ctx = info.get("max_input_tokens") or info.get("max_tokens") or info.get("context_window")
            if ctx:
                result["context"] = int(ctx)
            result["found"] = True
            result["cost_unit"] = "per_token"
            return result
    except Exception as e:
        _logger.debug("Failed to get model info from litellm: %s", e)
    return result
