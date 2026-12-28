"""Optional soft-dependency model selection through TypeSafe Jev."""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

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
    provider_model: str | None = None,
    **kwargs: Any,
) -> ModelChoice:
    """Choose a candidate via Jev, falling back safely to the first candidate."""
    if provider_model is None:
        for alias in (
            "selection_model", "decision_model", "model_selection",
            "configured_model", "named_model",
        ):
            alias_value = kwargs.pop(alias, None)
            if alias_value is not None:
                provider_model = alias_value
                break
    if kwargs:
        unexpected = next(iter(kwargs))
        raise TypeError(f"choose_model() got an unexpected keyword argument '{unexpected}'")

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
    address = None
    extra_headers: Mapping[str, str] | None = None
    provider_name = "typesafe"
    if provider_model:
        provider_name = str(provider_model).partition("/")[0] or str(provider_model)
        try:
            from snodo.decision_endpoint import (
                DecisionEndpointError, resolve_decision_endpoint,
            )
        except Exception:
            return fallback(
                f"unavailable: provider {provider_name} Jev address lookup is unavailable"
            )
        try:
            decision_endpoint = resolve_decision_endpoint(provider_model)
        except DecisionEndpointError as exc:
            reason = str(exc) or f"provider {provider_name} cannot be used"
            if provider_name not in reason:
                reason = f"provider {provider_name}: {reason}"
            return fallback(f"unavailable: {reason}")
        except Exception:
            return fallback(f"unavailable: provider {provider_name} could not be used")
        address = decision_endpoint.address
        if not address:
            return fallback(f"unavailable: provider {provider_name} has no decision address")
        if not decision_endpoint.key:
            return fallback(f"unavailable: provider {provider_name} has no API key")
        endpoint = address
        key = decision_endpoint.key
        model = decision_endpoint.model
        extra_headers = decision_endpoint.extra_headers
    elif key is None or endpoint is None:
        try:
            from snodo.config import ConfigManager

            manager = ConfigManager()
            providers = manager.get_providers()
            configured_name = next((name for name in ("typesafe", "jev") if name in providers), None)
            if configured_name is not None:
                provider_name = configured_name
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
        if address is not None:
            payload = _request(
                key, address, model, truncated, questions, timeout_seconds,
                address=address, headers=extra_headers,
            )
        else:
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
        status = exc.response.status_code
        reason = (
            f"error: HTTP {status} from the decision API for provider "
            f"{provider_name}, model {model}"
        )
        hint = _http_status_hint(status, provider_name)
        if hint:
            reason = f"{reason}; {hint}"
        return fallback(reason)
    except httpx.HTTPError:
        return fallback("error: could not complete the HTTP request. Check the endpoint and network")
    except (ValueError, TypeError, OSError, json.JSONDecodeError):
        return fallback("error: malformed response; check the decision API response")


def _http_status_hint(status: int, provider: str) -> str:
    """Return one short next step for a refused selection request."""
    if status == 401:
        return "check the provider's API key"
    if status == 403:
        return (
            "the key may not be allowed to use this model, or the model is not "
            f"enabled; run `snodo models --provider {provider}` to list what the provider offers"
        )
    if status == 404:
        return (
            "check the model id and the decision address; run "
            f"`snodo models --provider {provider}` to list what the provider offers"
        )
    if status in (402, 429):
        return "a limit or balance was reached"
    return ""


@dataclass(frozen=True)
class SampleInfo:
    sampled: bool
    temperature: float | None
    probability: float | None
    top_model: str


def sample_choice(
    choice: ModelChoice,
    candidates: Iterable[str],
    temperature: float | None,
    floors: Mapping[str, float] | None,
    rng: Any,
) -> tuple[str, SampleInfo]:
    """Draw a model from Jev's probabilities, optionally tempered and floored.

    A None temperature, a default decision, and a choice without
    probabilities all pass the choice through unchanged. Temperature zero
    returns Jev's top pick without sampling. Above zero the probabilities
    are sharpened or flattened by ``p ** (1 / temperature)``, candidate
    floors are applied, and one model is drawn from ``rng``.
    """
    ordered = list(dict.fromkeys(candidates))
    probabilities = choice.probabilities or {}
    top_model = _top_candidate(ordered, probabilities, choice.model)

    def passthrough() -> tuple[str, SampleInfo]:
        return choice.model, SampleInfo(
            sampled=False,
            temperature=temperature,
            probability=choice.probability,
            top_model=top_model,
        )

    if temperature is None or choice.decided_by == "default" or not probabilities:
        return passthrough()
    if temperature <= 0:
        top_probability = probabilities.get(top_model)
        if (
            isinstance(top_probability, (int, float))
            and not isinstance(top_probability, bool)
            and math.isfinite(top_probability)
        ):
            probability: float | None = float(top_probability)
        else:
            probability = choice.probability
        return top_model, SampleInfo(False, temperature, probability, top_model)
    weights: dict[str, float] = {}
    exponent = 1.0 / temperature
    for candidate in ordered:
        value = probabilities.get(candidate)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        p = float(value)
        if not math.isfinite(p) or p <= 0:
            continue
        try:
            weight = p ** exponent
        except OverflowError:
            continue
        if math.isfinite(weight) and weight > 0:
            weights[candidate] = weight
    if not weights:
        return top_model, SampleInfo(False, temperature, None, top_model)

    total = sum(weights.values())
    shares = {candidate: weight / total for candidate, weight in weights.items()}
    if floors:
        shares = _apply_floors(weights, floors)

    draw = rng.random()
    threshold = draw * sum(shares.values())
    cumulative = 0.0
    chosen = top_model if top_model in shares else next(iter(shares))
    for candidate, share in shares.items():
        cumulative += share
        if threshold < cumulative:
            chosen = candidate
            break
    return chosen, SampleInfo(True, temperature, shares.get(chosen, 0.0), top_model)


def _top_candidate(
    ordered: Iterable[str], probabilities: Mapping[str, float], fallback: str
) -> str:
    """Return the candidate with the largest usable raw probability."""
    best: str | None = None
    best_probability = -math.inf
    for candidate in ordered:
        value = probabilities.get(candidate)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        p = float(value)
        if math.isfinite(p) and p > best_probability:
            best, best_probability = candidate, p
    if best is not None:
        return best
    ordered_list = list(ordered)
    if fallback in ordered_list:
        return fallback
    return ordered_list[0] if ordered_list else fallback


def _apply_floors(weights: Mapping[str, float], floors: Mapping[str, float]) -> dict[str, float]:
    """Raise candidates below their floor, redistributing the remaining share."""
    valid = {
        candidate: float(floor)
        for candidate in weights
        if isinstance((floor := floors.get(candidate)), (int, float))
        and not isinstance(floor, bool)
        and math.isfinite(floor)
        and 0 < floor <= 0.5
    }
    if not valid:
        total = sum(weights.values())
        return {candidate: weight / total for candidate, weight in weights.items()}
    pinned: dict[str, float] = {}
    remaining = dict(weights)
    while remaining:
        budget = 1.0 - sum(pinned.values())
        if budget <= 0:
            break
        remaining_total = sum(remaining.values())
        if remaining_total <= 0:
            break
        shares = {
            candidate: (
                pinned[candidate]
                if candidate in pinned
                else remaining[candidate] / remaining_total * budget
            )
            for candidate in weights
        }
        newly = [
            candidate for candidate in remaining
            if shares[candidate] < valid.get(candidate, 0.0)
        ]
        if not newly:
            return shares
        for candidate in newly:
            pinned[candidate] = valid[candidate]
            del remaining[candidate]
    if pinned:
        total = sum(pinned.values())
        if total > 0:
            return {candidate: share / total for candidate, share in pinned.items()}
    total = sum(weights.values())
    return {candidate: weight / total for candidate, weight in weights.items()}
