"""Read per-model recon statistics from the append-only audit history."""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from snodo.infrastructure.model_catalog import lookup
from snodo.infrastructure.model_scorer import ModelStats


def _audit_events(log_path: Path) -> Iterable[dict[str, Any]]:
    """Stream decodable audit event objects from current and weekly logs."""
    archives = sorted(log_path.parent.glob(log_path.name + ".*-w*"), key=lambda p: p.name)
    for path in [*archives, log_path]:
        if not path.is_file():
            continue
        try:
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if isinstance(event, dict):
                        yield event
        except OSError:
            continue


def _model_rates(model: str) -> tuple[float, float, int] | None:
    """Return (input rate, output rate, divisor) from the catalog, or None."""
    try:
        pricing = lookup(model)
        input_cost, output_cost = pricing.get("input_cost"), pricing.get("output_cost")
        if input_cost in (None, "unknown") or output_cost in (None, "unknown"):
            return None
        unit = pricing.get("cost_unit")
        divisor = 1_000_000 if unit == "per_1m" else 1 if unit == "per_token" else None
        if divisor is None:
            return None
        return float(input_cost), float(output_cost), divisor
    except (TypeError, ValueError, OverflowError):
        return None


def _cost_from_rates(
    rates: tuple[float, float, int] | None, input_tokens: int | float, output_tokens: int | float
) -> float | None:
    if rates is None:
        return None
    try:
        return (rates[0] * input_tokens + rates[1] * output_tokens) / rates[2]
    except (TypeError, ValueError, OverflowError):
        return None


def _model_cost_usd(model: str, input_tokens: int | float, output_tokens: int | float) -> float | None:
    """Price a call using catalog input/output rates and their declared unit."""
    return _cost_from_rates(_model_rates(model), input_tokens, output_tokens)


def _valid_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def get_model_history(
    project_root: str | Path,
    activity: str = "recon",
    models: list[str] | None = None,
) -> list[ModelStats]:
    """Return observed statistics for recon, validator, or coder model calls.

    Unknown duration, token, and price inputs remain unknown at model level:
    no partial averages conceal missing usage data.
    """
    if activity not in {"recon", "validators", "coder"}:
        raise ValueError(f"Unsupported model history activity: {activity}")

    allowed = set(models) if models is not None else None
    grouped: dict[str, list[tuple[bool | None, Any, Any, Any]]] = defaultdict(list)

    if activity in {"validators", "coder"}:
        jobs_dir = Path(project_root) / ".snodo" / "jobs"
        try:
            job_dirs = sorted(path for path in jobs_dir.iterdir() if path.is_dir())
        except OSError:
            job_dirs = []
        for job_dir in job_dirs:
            try:
                state = json.loads((job_dir / "state.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(state, dict) or not isinstance(state.get("usage"), list):
                continue
            for item in state["usage"]:
                if not isinstance(item, dict):
                    continue
                role = item.get("role")
                if activity == "validators":
                    if not isinstance(role, str) or not role.startswith("validator:"):
                        continue
                elif role != "coder":
                    continue
                model = item.get("model") or item.get("served_model")
                if not isinstance(model, str) or not model:
                    continue
                if allowed is not None and model not in allowed:
                    matches = [candidate for candidate in allowed if candidate.endswith("/" + model)]
                    if len(matches) != 1:
                        continue
                    model = matches[0]
                duration = item.get("duration_ms")
                inp, out = item.get("input_tokens"), item.get("output_tokens")
                if not _valid_number(duration) or duration < 0:
                    duration = None
                if not _valid_number(inp) or inp < 0:
                    inp = None
                if not _valid_number(out) or out < 0:
                    out = None
                # Coder usage outcomes describe provider calls, not task gate results.
                grouped[model].append((item.get("outcome") == "success" if activity == "validators" else None, duration, inp, out))
        if activity == "coder":
            return [ModelStats(item.model, item.calls, None, item.median_duration_ms,
                               item.avg_total_tokens, item.avg_cost_usd)
                    for item in _build_stats(grouped)]
        return _build_stats(grouped)

    root = Path(project_root)
    log_path = root / ".snodo" / "audit.log"

    for event in _audit_events(log_path):
        if event.get("event_type") != "recon_completed":
            continue
        data = event.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("usage"), list):
            continue
        succeeded = data.get("succeeded_agents")
        if not isinstance(succeeded, list):
            continue
        for item in data["usage"]:
            if not isinstance(item, dict) or not isinstance(item.get("agent"), str):
                continue
            # `model` is the configured choice and is stable across provider
            # aliases; served_model is only a fallback when that is absent.
            model = item.get("model") or item.get("served_model")
            if not isinstance(model, str) or not model or (allowed is not None and model not in allowed):
                continue
            calls = item.get("calls", 1)
            if not isinstance(calls, int) or isinstance(calls, bool) or calls < 1:
                continue
            duration = item.get("duration_ms")
            inp, out = item.get("input_tokens"), item.get("output_tokens")
            if not _valid_number(duration) or duration < 0:
                duration = None
            if not _valid_number(inp) or inp < 0:
                inp = None
            if not _valid_number(out) or out < 0:
                out = None
            grouped[model].extend((item["agent"] in succeeded, duration, inp, out) for _ in range(calls))

    return _build_stats(grouped)


def _build_stats(grouped: dict[str, list[tuple[bool | None, Any, Any, Any]]]) -> list[ModelStats]:
    stats: list[ModelStats] = []
    for model, entries in grouped.items():
        durations = [entry[1] for entry in entries]
        input_tokens = [entry[2] for entry in entries]
        output_tokens = [entry[3] for entry in entries]
        complete_duration = all(value is not None for value in durations)
        complete_tokens = all(value is not None for value in input_tokens + output_tokens)
        avg_tokens = (
            sum(a + b for a, b in zip(input_tokens, output_tokens)) / len(entries)
            if complete_tokens else None
        )
        # Look the rates up once per model: a catalog lookup per entry made
        # history scans of ~100k calls take about an hour.
        rates = _model_rates(model)
        costs = [
            _cost_from_rates(rates, a, b) if a is not None and b is not None else None
            for a, b in zip(input_tokens, output_tokens)
        ]
        avg_cost = sum(costs) / len(costs) if costs and all(v is not None for v in costs) else None
        stats.append(ModelStats(
            model=model,
            calls=len(entries),
            successes=sum(1 for entry in entries if entry[0] is True),
            median_duration_ms=statistics.median(durations) if complete_duration else None,
            avg_total_tokens=avg_tokens,
            avg_cost_usd=avg_cost,
        ))
    return sorted(stats, key=lambda item: item.model)
