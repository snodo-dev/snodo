"""Aligned terminal dashboard view for model usage statistics."""

from __future__ import annotations

from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import DataTable, Static


def _number(value: Any, digits: int = 0) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{digits}f}" if digits else f"{int(value):,}"
    except (TypeError, ValueError, OverflowError):
        return "—"


def _daily_text(by_day: list[dict[str, Any]]) -> str:
    maximum = max((float(day.get("input_tokens") or 0) + float(day.get("output_tokens") or 0)
                   for day in by_day), default=0)
    lines = ["Daily tokens", "Date         Input      Output     Total      Tokens"]
    for day in by_day:
        input_tokens = int(day.get("input_tokens") or 0)
        output_tokens = int(day.get("output_tokens") or 0)
        scale = 20 / maximum if maximum else 0
        bar = "█" * round(input_tokens * scale) + "▓" * round(output_tokens * scale)
        date = str(day.get("date", ""))
        label = date[5:] if len(date) >= 10 else date
        lines.append(f"{label:<12} {_number(input_tokens):>10} {_number(output_tokens):>10} "
                     f"{_number(input_tokens + output_tokens):>10}  {bar or '—'}")
    return "\n".join(lines)


class StatsView(VerticalScroll):
    """Summary, aligned daily usage, and a per-model table."""

    DEFAULT_CSS = "StatsView { height: 1fr; } StatsView DataTable { height: auto; min-height: 3; }"

    def compose(self) -> ComposeResult:
        yield Static("", id="stats-summary")
        yield Static("", id="stats-daily")
        yield Static("By model", classes="stats-heading")
        yield DataTable(id="stats-models", cursor_type="none")
        yield Static("", id="stats-notes")

    def on_mount(self) -> None:
        table = self.query_one("#stats-models", DataTable)
        table.add_column("Model")
        for column in ("Calls", "Input", "Output", "Cache hit", "Tok/s", "Avg call",
                       "First token", "Cost", "Landed", "First try"):
            table.add_column(Text(column, justify="right"), key=column)

    def update(self, content: Any) -> None:
        """Display the existing dashboard loading or error message."""
        self.query_one("#stats-summary", Static).update(str(content))

    def update_data(self, data: dict[str, Any]) -> None:
        """Update the view from one model-stats snapshot."""
        days = data.get("window_days", 7)
        totals = data.get("totals") or {}
        cache_pct = totals.get("cache_hit_pct")
        cache_label = f"{_number(cache_pct, 1)}%" if cache_pct is not None else "—"
        self.query_one("#stats-summary", Static).update(
            f"Stats · {days}d\n"
            f"{_number(totals.get('calls'))} calls · {_number(totals.get('input_tokens'))} input tokens · "
            f"{_number(totals.get('output_tokens'))} output tokens · {cache_label} cache hit rate · "
            f"{_number(totals.get('cost'), 2)} cost")
        by_day = data.get("by_day") or []
        daily = _daily_text(by_day)
        if not by_day:
            daily += f"\nNo model usage recorded in the last {days} days."
        self.query_one("#stats-daily", Static).update(daily)

        table = self.query_one("#stats-models", DataTable)
        table.clear()
        for model in data.get("models") or []:
            cache = model.get("cache_hit_pct")
            median = model.get("median_call_seconds")
            first_token = model.get("first_token_seconds")
            rate = model.get("first_try_rate")
            values = [
                _number(model.get("calls")), _number(model.get("input_tokens")),
                _number(model.get("output_tokens")),
                f"{_number(cache, 1)}%" if cache is not None else "—",
                _number(model.get("output_tokens_per_second"), 1),
                f"{_number(median, 1)}s" if median is not None else "—",
                _number(first_token, 1), _number(model.get("cost"), 2),
                _number(model.get("landed")),
                f"{_number(float(rate) * 100, 1)}%" if rate is not None else "—",
            ]
            table.add_row(str(model.get("model") or ""), *(Text(value, justify="right") for value in values))
        notes = data.get("notes") or []
        self.query_one("#stats-notes", Static).update("\n".join(str(note) for note in notes))
