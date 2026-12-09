"""Text rendering for the terminal dashboard Stats view."""

from __future__ import annotations

from typing import Any

from textual.widgets import Static


def _number(value: Any, digits: int = 0) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):,.{digits}f}" if digits else f"{int(value):,}"
    except (TypeError, ValueError, OverflowError):
        return "n/a"


def render_stats(data: dict[str, Any]) -> str:
    """Render a ``model_stats`` result as readable terminal text."""
    days = data.get("window_days", 7)
    totals = data.get("totals") or {}
    models = data.get("models") or []
    cache_pct = (float(totals.get("cache_read_tokens") or 0) / float(totals["input_tokens"]) * 100
                 if totals.get("input_tokens") else None)
    lines = [f"Stats · {days}d",
             f"{_number(totals.get('calls'))} calls · {_number(totals.get('input_tokens'))} input tokens · "
             f"{_number(totals.get('output_tokens'))} output tokens · "
             f"{_number(cache_pct, 1) + chr(37) if cache_pct is not None else 'n/a'} cache hit rate · {_number(totals.get('cost'), 2)} cost",
             "", "Daily tokens", "Legend: █ input  ▓ output"]
    by_day = data.get("by_day") or []
    maximum = max((float(day.get("input_tokens") or 0) + float(day.get("output_tokens") or 0) for day in by_day), default=0)
    if not by_day:
        lines.append(f"No model usage recorded in the last {days} days.")
    else:
        for day in by_day:
            input_tokens = int(day.get("input_tokens") or 0)
            output_tokens = int(day.get("output_tokens") or 0)
            scale = 20 / maximum if maximum else 0
            bar = "█" * round(input_tokens * scale) + "▓" * round(output_tokens * scale)
            date = str(day.get("date", ""))
            lines.append(f"{_number(input_tokens + output_tokens):>10} {bar or '—'} {date[5:] if len(date) >= 10 else date}")
    lines.extend(("", "By model", "Model | Calls | Input | Output | Cache hit | Tok/s | Avg call | First token | Cost | Landed | First try"))
    for model in models:
        first_token = model.get("first_token_seconds")
        cache = model.get("cache_hit_pct")
        median = model.get("median_call_seconds")
        rate = model.get("first_try_rate")
        values = [str(model.get("model") or ""), _number(model.get("calls")),
                  _number(model.get("input_tokens")), _number(model.get("output_tokens")),
                  f"{_number(cache, 1)}%" if cache is not None else "n/a",
                  _number(model.get("output_tokens_per_second"), 1),
                  f"{_number(median, 1)}s" if median is not None else "n/a",
                  "not recorded" if first_token is None else _number(first_token, 1),
                  _number(model.get("cost"), 2), _number(model.get("landed")),
                  f"{_number(float(rate) * 100, 1)}%" if rate is not None else "n/a"]
        lines.append(" | ".join(values))
    notes = data.get("notes") or []
    if notes:
        lines.extend(("", *[str(note) for note in notes]))
    return "\n".join(lines)


class StatsView(Static):
    """Static terminal widget consuming plain model statistics."""

    DEFAULT_CSS = "StatsView { height: 1fr; overflow-y: auto; }"

    def update_data(self, data: dict[str, Any]) -> None:
        self.update(render_stats(data))
