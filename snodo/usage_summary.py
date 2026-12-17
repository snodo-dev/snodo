"""Normalize model usage records into consistent, display-ready summaries.

Provider-reported generation speed, when available, is read from
``output_tokens_per_second``. No rate is inferred from wall-clock elapsed time;
calculated rates use the sum of per-call ``duration_ms`` values for model calls
instead. In-place coder records report wall-clock process time in
``duration_ms``; that time is kept in ``wall_time_seconds`` and never mixed
into model time or used for a calculated rate.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable, Mapping
from typing import Any

_DASH = "—"


def _number(record: Mapping[str, Any], primary: str, fallback: str) -> int | float | None:
    value = record.get(primary)
    if value is None:
        value = record.get(fallback)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _duration_seconds(record: Mapping[str, Any]) -> float | None:
    duration_ms = record.get("duration_ms")
    if (
        isinstance(duration_ms, bool)
        or not isinstance(duration_ms, (int, float))
        or duration_ms <= 0
    ):
        return None
    return duration_ms / 1000


def summarize_usage(
    records: Iterable[Mapping[str, Any]], total_elapsed_seconds: float | None = None
) -> dict[str, Any]:
    """Return per-role rows and a total row for usage records.

    ``total_elapsed_seconds`` is retained as summary metadata for callers that
    compare model-call time with end-to-end run time; rates use call durations.
    Missing token data remains ``None``, never zero. ``time_seconds`` is model
    call time and ``wall_time_seconds`` is in-place coder process time; either
    is ``None`` when unknown, and rates are calculated from model time only.
    """
    grouped: OrderedDict[str, dict[str, Any]] = OrderedDict()
    model_grouped: OrderedDict[tuple[str, str | None], dict[str, Any]] = OrderedDict()
    for record in records:
        role_value = record.get("role", record.get("agent", "unknown"))
        role = str(role_value) if role_value is not None else "unknown"
        model_value = record.get("model")
        model = model_value if isinstance(model_value, str) and model_value else None

        def new_row() -> dict[str, Any]:
            return {
                "role": role,
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "_input_known": False,
                "_output_known": False,
                "time_seconds": 0.0,
                "_time_known": False,
                "wall_time_seconds": 0.0,
                "_wall_time_known": False,
                "_rate_output_tokens": 0,
                "_rate_output_known": False,
                "_reported_rates": [],
            }

        row = grouped.setdefault(role, new_row())
        model_row = model_grouped.setdefault((role, model), {**new_row(), "model": model})
        for row in (row, model_row):
            row["calls"] += 1
        input_tokens = _number(record, "input_tokens", "prompt_tokens")
        output_tokens = _number(record, "output_tokens", "completion_tokens")
        for row in (grouped[role], model_row):
            if input_tokens is not None:
                row["input_tokens"] += input_tokens
                row["_input_known"] = True
            if output_tokens is not None:
                row["output_tokens"] += output_tokens
                row["_output_known"] = True
        seconds = _duration_seconds(record)
        is_wall = record.get("source") == "inplace_coder"
        if not is_wall and output_tokens is not None:
            for row in (grouped[role], model_row):
                row["_rate_output_tokens"] += output_tokens
                row["_rate_output_known"] = True
        if seconds is not None:
            for row in (grouped[role], model_row):
                if is_wall:
                    row["wall_time_seconds"] += seconds
                    row["_wall_time_known"] = True
                else:
                    row["time_seconds"] += seconds
                    row["_time_known"] = True
        reported_rate = record.get("output_tokens_per_second")
        if isinstance(reported_rate, (int, float)) and not isinstance(reported_rate, bool) and reported_rate > 0:
            for row in (grouped[role], model_row):
                row["_reported_rates"].append((reported_rate, output_tokens))

    rows = list(grouped.values())
    model_rows = list(model_grouped.values())
    total = {
        "role": "total",
        "calls": sum(row["calls"] for row in rows),
        "input_tokens": sum(row["input_tokens"] for row in rows if row["_input_known"]),
        "output_tokens": sum(row["output_tokens"] for row in rows if row["_output_known"]),
        "_input_known": any(row["_input_known"] for row in rows),
        "_output_known": any(row["_output_known"] for row in rows),
        "time_seconds": sum(row["time_seconds"] for row in rows if row["_time_known"]),
        "_time_known": any(row["_time_known"] for row in rows),
        "wall_time_seconds": sum(row["wall_time_seconds"] for row in rows if row["_wall_time_known"]),
        "_wall_time_known": any(row["_wall_time_known"] for row in rows),
        "_rate_output_tokens": sum(row["_rate_output_tokens"] for row in rows if row["_rate_output_known"]),
        "_rate_output_known": any(row["_rate_output_known"] for row in rows),
        "_reported_rates": [rate for row in rows for rate in row["_reported_rates"]],
    }
    for row in [*rows, total, *model_rows]:
        reported = row["_reported_rates"]
        if reported:
            weighted = [(rate, tokens) for rate, tokens in reported if tokens is not None and tokens > 0]
            row["output_tokens_per_second"] = (
                sum(rate * tokens for rate, tokens in weighted) / sum(tokens for _, tokens in weighted)
                if weighted else sum(rate for rate, _ in reported) / len(reported)
            )
            row["rate_source"] = "reported"
        elif row["_time_known"] and row["time_seconds"] > 0 and row["_rate_output_known"]:
            row["output_tokens_per_second"] = row["_rate_output_tokens"] / row["time_seconds"]
            row["rate_source"] = "calculated"
        else:
            row["output_tokens_per_second"] = None
            row["rate_source"] = None
        row["input_tokens"] = row["input_tokens"] if row["_input_known"] else None
        row["output_tokens"] = row["output_tokens"] if row["_output_known"] else None
        row["time_seconds"] = row["time_seconds"] if row["_time_known"] else None
        row["wall_time_seconds"] = row["wall_time_seconds"] if row["_wall_time_known"] else None
        for internal in (
            "_input_known",
            "_output_known",
            "_time_known",
            "_wall_time_known",
            "_rate_output_tokens",
            "_rate_output_known",
            "_reported_rates",
        ):
            del row[internal]
    return {"rows": rows, "total": total, "total_elapsed_seconds": total_elapsed_seconds, "model_rows": model_rows}


def _time_text(row: Mapping[str, Any]) -> str:
    model = row.get("time_seconds")
    wall = row.get("wall_time_seconds")
    model_known = isinstance(model, (int, float)) and not isinstance(model, bool) and model > 0
    wall_known = isinstance(wall, (int, float)) and not isinstance(wall, bool) and wall > 0
    if model_known and wall_known:
        return f"{model:.1f}s model + {wall:.1f}s wall"
    if wall_known:
        return f"{wall:.1f}s wall"
    if model_known:
        return f"{model:.1f}s"
    return _DASH


def render_usage_summary(
    summary: Mapping[str, Any], total_elapsed_seconds: float | None = None
) -> list[str]:
    """Render a summary, optionally showing recon wall time in its total row."""
    lines = ["Usage: role | input tokens | output tokens | model time / wall time | output tok/s"]
    role_rows = summary.get("rows", [])
    model_rows = summary.get("model_rows")
    show_models = bool(model_rows) and any(
        row.get("model") and row.get("model") != row.get("role") for row in model_rows
    )
    rows = [*(model_rows if show_models else role_rows), summary.get("total", {})]
    for row in rows:
        input_tokens = row.get("input_tokens")
        output_tokens = row.get("output_tokens")
        if row.get("role") == "total" and total_elapsed_seconds is not None:
            time_text = f"{max(0.0, total_elapsed_seconds):.1f}s"
        else:
            time_text = _time_text(row)
        rate = row.get("output_tokens_per_second")
        source = row.get("rate_source")
        rate_text = "n/a" if rate is None else f"{rate:.1f} {('R' if source == 'reported' else 'C')}"
        role = row.get("role", "total")
        model = row.get("model")
        label = f"{role} ({model})" if show_models and model and model != role else role
        lines.append(
            f"{label}: {input_tokens if input_tokens is not None else 'n/a'} | "
            f"{output_tokens if output_tokens is not None else 'n/a'} | {time_text} | {rate_text}"
        )
    return lines
