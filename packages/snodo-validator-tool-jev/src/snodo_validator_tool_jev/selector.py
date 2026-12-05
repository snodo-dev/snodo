"""Optional soft-dependency model selection through TypeSafe Jev."""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping

import httpx

from . import _request


@dataclass(frozen=True)
class ModelChoice:
    model: str
    decided_by: str
    probability: float | None
    reason: str
    probabilities: dict[str, float] | None = None
    confidence: float | None = None


_MAX_DESCRIPTION_CHARS = 500


_OBJECTIVES = {
    "quality": "the highest-quality result",
    "success_rate": "the greatest likelihood of completing successfully",
    "cost": "the lowest cost",
    "speed": "the fastest completion",
    "balanced": "the best balance of quality, success rate, cost, and speed",
}


def choose_model(
    candidates: Iterable[str], objective: str, task_text: str, *,
    warn: Callable[[str], object] | None = None,
    api_key_env: str = "TYPESAFE_API_KEY",
    base_url: str | None = None,
    api_key: str | None = None,
    model: str = "jev-latest",
    timeout_seconds: float = 15,
    max_input_chars: int = 20000,
    descriptions: Mapping[str, str] | None = None,
) -> ModelChoice:
    """Choose a candidate via Jev, falling back safely to the first candidate."""
    ordered = list(dict.fromkeys(candidates))
    if not ordered:
        raise ValueError("candidates must not be empty")
    if objective not in _OBJECTIVES:
        raise ValueError("unsupported model-selection objective")
    if len(ordered) == 1:
        return ModelChoice(ordered[0], "default", None, "only one candidate")

    def fallback(reason: str) -> ModelChoice:
        if warn is not None:
            warn(f"TypeSafe Jev {reason}; the first configured model is used.")
        return ModelChoice(ordered[0], "default", None, reason)

    endpoint = base_url
    key = api_key
    if key is None or endpoint is None:
        try:
            from snodo.config import ConfigManager

            manager = ConfigManager()
            providers = manager.get_providers()
            provider_name = next((name for name in ("typesafe", "jev") if name in providers), None)
            if provider_name is not None:
                provider = providers[provider_name]
                if key is None:
                    try:
                        key = manager.resolve_provider_key(provider_name, provider)
                    except Exception:
                        return fallback(f"unavailable: provider {provider_name} API key could not be resolved")
                    if not key:
                        return fallback(f"unavailable: provider {provider_name} has no resolvable API key")
                if endpoint is None and provider.base_url:
                    endpoint = provider.base_url
        except Exception:
            return fallback("unavailable: Snodo provider configuration could not be loaded")
    if key is None:
        key = os.environ.get(api_key_env)
    if not key:
        return fallback(f"unavailable: environment variable {api_key_env} is not set")
    if endpoint is None:
        endpoint = "https://api.typesafe.ai"
    truncated = task_text[:max(0, max_input_chars)]
    criteria = {
        candidate: (
            f"{candidate}: {description[:_MAX_DESCRIPTION_CHARS]}"
            if descriptions is not None
            and isinstance(description := descriptions.get(candidate), str)
            and description.strip()
            else candidate
        )
        for candidate in ordered
    }
    questions = {
        "model": {
            "type": "choice",
            "instructions": (
                f"The objective is {_OBJECTIVES[objective]}. Which candidate is best suited "
                f"to this task?\n\nTask:\n{truncated}"
            ),
            "criteria": criteria,
        }
    }
    try:
        payload = _request(key, endpoint.rstrip("/"), model, truncated, questions, timeout_seconds)
        if not isinstance(payload, dict) or not isinstance(payload.get("answers"), dict):
            return fallback("error: malformed response; expected an answers object")
        answer = payload["answers"].get("model")
        if not isinstance(answer, dict):
            return fallback("error: malformed response; an answer is missing or invalid")
        chosen = answer.get("choice")
        probabilities = answer.get("probabilities")
        probability = probabilities.get(chosen) if isinstance(probabilities, dict) else None
        if (chosen not in ordered or isinstance(probability, bool)
                or not isinstance(probability, (int, float))):
            return fallback("error: malformed response; choice or probability is invalid")
        candidate_probabilities = {
            candidate: float(value)
            for candidate, value in probabilities.items()
            if candidate in ordered
            and not isinstance(value, bool)
            and isinstance(value, (int, float))
        }
        confidence = answer.get("confidence")
        if (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                or not math.isfinite(confidence)):
            confidence = None
        else:
            confidence = float(confidence)
        return ModelChoice(chosen, "jev", float(probability), "", candidate_probabilities, confidence)
    except httpx.TimeoutException:
        return fallback("error: request timed out. Check the endpoint or increase timeout_seconds")
    except httpx.HTTPStatusError as exc:
        return fallback(f"error: HTTP {exc.response.status_code} from the decision API")
    except httpx.HTTPError:
        return fallback("error: could not complete the HTTP request. Check the endpoint and network")
    except (ValueError, TypeError, OSError, json.JSONDecodeError):
        return fallback("error: malformed response; check the decision API response")
