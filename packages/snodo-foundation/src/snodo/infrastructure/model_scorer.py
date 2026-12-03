"""Deterministic, history-based scoring of candidate models."""

from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class ModelStats:
    """Observed outcomes and resource use for one model."""

    model: str
    calls: int
    successes: int | None
    median_duration_ms: float | None = None
    avg_total_tokens: float | None = None
    avg_cost_usd: float | None = None


@dataclass(frozen=True)
class ModelScoreResult:
    """Selection result and per-candidate scores."""

    pick: str | None
    abstained: bool
    reason: str
    scores: Mapping[str, float]


def score_models(
    stats: Sequence[ModelStats],
    candidates: Sequence[str],
    objective: str,
    min_calls: int = 10,
) -> ModelScoreResult:
    """Rank candidates from historical statistics without performing I/O.

    Scores are oriented so larger is always better. For cost and speed they
    are negated; balanced scores are the mean of min-max normalized success,
    cost, and duration utility.
    """
    objectives = {"quality", "success_rate", "cost", "speed", "balanced"}
    if objective not in objectives:
        raise ValueError(f"Unknown model selection objective: {objective}")

    by_model = {item.model: item for item in stats}
    selected: list[ModelStats] = []
    for model in candidates:
        item = by_model.get(model)
        if item is None:
            return ModelScoreResult(None, True, f"No statistics for model '{model}'", {})
        if item.calls < min_calls:
            return ModelScoreResult(None, True, f"Model '{model}' has fewer than {min_calls} calls", {})
        selected.append(item)

    if any(item.successes is None for item in selected):
        return ModelScoreResult(None, True, "Quality metric is unknown for a candidate", {})

    if objective == "balanced":
        metrics = [
            (item.successes / item.calls, item.avg_cost_usd, item.median_duration_ms)
            for item in selected
        ]
        if any(cost is None for _, cost, _ in metrics):
            return ModelScoreResult(None, True, "Cost metric is unknown for a candidate", {})
        if any(duration is None for _, _, duration in metrics):
            return ModelScoreResult(None, True, "Duration metric is unknown for a candidate", {})

        def utility(values: list[float], invert: bool = False) -> list[float]:
            low, high = min(values), max(values)
            if low == high:
                return [1.0] * len(values)
            return [((high - value) if invert else (value - low)) / (high - low) for value in values]

        success = utility([rate for rate, _, _ in metrics])
        cost = utility([float(cost) for _, cost, _ in metrics], invert=True)
        duration = utility([float(duration) for _, _, duration in metrics], invert=True)
        scores = {item.model: (success[i] + cost[i] + duration[i]) / 3 for i, item in enumerate(selected)}
    elif objective in {"quality", "success_rate"}:
        scores = {item.model: item.successes / item.calls for item in selected}
    elif objective == "cost":
        if any(item.avg_cost_usd is None for item in selected):
            return ModelScoreResult(None, True, "Cost metric is unknown for a candidate", {})
        scores = {item.model: -float(item.avg_cost_usd) for item in selected}
    else:  # speed
        if any(item.median_duration_ms is None for item in selected):
            return ModelScoreResult(None, True, "Duration metric is unknown for a candidate", {})
        scores = {item.model: -float(item.median_duration_ms) for item in selected}

    pick = max(candidates, key=lambda model: scores[model])
    return ModelScoreResult(pick, False, "", scores)
