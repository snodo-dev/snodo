"""Estimate model prices from the cached models.dev catalog.

FILE: snodo/infrastructure/model_price_estimate.py

Pure, read-only helpers for pricing the model names recorded in usage rows.
Cost is operational telemetry and stays local (ADR 034).  The estimator reads
the cached catalog only and never performs network access or raises.
"""

from dataclasses import dataclass
from math import isfinite
import re
from typing import Any, Optional

from snodo.infrastructure.model_catalog import get_cached_catalog

# External CLI coder namespaces that may prefix a recorded model name.
_CODER_PREFIXES = (
    "opencode-cli/",
    "opencode/",
    "claude-cli/",
    "codex-cli/",
    "agy/",
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class PriceEstimate:
    """Dollar price per million tokens and the matched catalog entry."""

    input: float
    output: float
    cache_read: Optional[float]
    matched_id: str
    exact: bool


@dataclass(frozen=True)
class _Candidate:
    model_id: str
    normalised: str
    input: float
    output: float
    cache_read: Optional[float]


def _number(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return float(value)
    return None


def _drop_coder_prefix(name: str) -> str:
    changed = True
    while changed:
        changed = False
        for prefix in _CODER_PREFIXES:
            if name.startswith(prefix):
                name = name[len(prefix):]
                changed = True
                break
    return name


def _normalise(name: str) -> str:
    """Lower-case, drop coder prefix, vendor segment and :tag suffix."""
    value = _drop_coder_prefix(name.strip().lower())
    if "/" in value:
        value = value.rsplit("/", 1)[1]
    return value.split(":", 1)[0]


def _tokens(value: str) -> list[str]:
    return _TOKEN_RE.findall(value)


def _contains_in_order(candidate: list[str], wanted: list[str]) -> bool:
    if len(wanted) > len(candidate):
        return False
    i = 0
    for token in candidate:
        if i < len(wanted) and token == wanted[i]:
            i += 1
    return i == len(wanted)


def _candidate_from_entry(model_id: str, entry: Any) -> Optional[_Candidate]:
    if not isinstance(entry, dict):
        return None
    cost = entry.get("cost")
    if not isinstance(cost, dict):
        return None
    inp = _number(cost.get("input"))
    outp = _number(cost.get("output"))
    if inp is None or outp is None:
        return None
    cache_read = _number(cost.get("cache_read"))
    return _Candidate(
        model_id=model_id,
        normalised=_normalise(model_id),
        input=inp,
        output=outp,
        cache_read=cache_read,
    )


def _provider_candidates(provider_data: Any) -> list[_Candidate]:
    if not isinstance(provider_data, dict):
        return []
    models = provider_data.get("models")
    if not isinstance(models, dict):
        return []
    candidates: list[_Candidate] = []
    for model_id in sorted(models):
        if not isinstance(model_id, str):
            continue
        candidate = _candidate_from_entry(model_id, models[model_id])
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def _best_match(
    name_normalised: str, candidates: list[_Candidate]
) -> Optional[PriceEstimate]:
    exact = [c for c in candidates if c.normalised == name_normalised]
    if exact:
        distinct = {_prices(c) for c in exact}
        if len(distinct) > 1:
            return None
        chosen = exact[0]
        return PriceEstimate(
            input=chosen.input,
            output=chosen.output,
            cache_read=chosen.cache_read,
            matched_id=chosen.model_id,
            exact=True,
        )

    wanted = _tokens(name_normalised)
    if not wanted:
        return None

    scored: list[tuple[int, _Candidate]] = []
    for candidate in candidates:
        cand_tokens = _tokens(candidate.normalised)
        if not _contains_in_order(cand_tokens, wanted):
            continue
        scored.append((len(cand_tokens) - len(wanted), candidate))
    if not scored:
        return None

    best_extra = min(extra for extra, _ in scored)
    best = [c for extra, c in scored if extra == best_extra]
    distinct_prices = {_prices(c) for c in best}
    if len(distinct_prices) > 1:
        return None
    chosen = best[0]
    return PriceEstimate(
        input=chosen.input,
        output=chosen.output,
        cache_read=chosen.cache_read,
        matched_id=chosen.model_id,
        exact=False,
    )


def _prices(candidate: _Candidate) -> tuple[float, float, Optional[float]]:
    return (candidate.input, candidate.output, candidate.cache_read)


def find_price(name: str, catalog: Optional[dict] = None) -> Optional[PriceEstimate]:
    """Return the best catalog price for *name*, or None.

    Never raises.  Entries under the ``openrouter`` provider are tried first;
    other providers are searched only when openrouter yields no match.
    """
    try:
        if not isinstance(name, str) or not name.strip():
            return None
        if catalog is None:
            catalog = get_cached_catalog()
        if not isinstance(catalog, dict):
            return None
        providers = catalog.get("providers")
        if not isinstance(providers, dict):
            return None

        normalised = _normalise(name)
        if not normalised:
            return None

        if "openrouter" in providers:
            candidates = _provider_candidates(providers["openrouter"])
            result = _best_match(normalised, candidates)
            if result is not None:
                return result

        for provider_name in sorted(providers):
            if provider_name == "openrouter":
                continue
            candidates = _provider_candidates(providers[provider_name])
            result = _best_match(normalised, candidates)
            if result is not None:
                return result
        return None
    except Exception:
        return None


def estimate_cost(
    name: str,
    uncached_input_tokens: int,
    cache_read_tokens: int,
    output_tokens: int,
    catalog: Optional[dict] = None,
) -> Optional[float]:
    """Estimate dollars for one usage row, or None when no price is found."""
    try:
        price = find_price(name, catalog)
        if price is None:
            return None
        cache_rate = price.cache_read if price.cache_read is not None else price.input
        return (
            uncached_input_tokens * price.input
            + cache_read_tokens * cache_rate
            + output_tokens * price.output
        ) / 1_000_000
    except Exception:
        return None
