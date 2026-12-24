"""Aligned terminal dashboard view for model usage statistics."""

from __future__ import annotations

from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import DataTable, Static


BASE_COLUMNS = ("Model", "Calls", "Input", "Output")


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


def _visible_columns(models: list[dict[str, Any]]) -> list[str]:
    columns = list(BASE_COLUMNS)
    if any(model.get("cache_hit_pct") is not None for model in models):
        columns.append("Cache hit")
    if any(model.get("output_tokens_per_second") is not None for model in models):
        columns.append("Tok/s")
    if any(model.get("median_call_seconds") is not None for model in models):
        columns.append("Avg call")
    if any(model.get("cost") is not None for model in models):
        columns.append("Cost")
    if any((model.get("landed") or 0) > 0 for model in models):
        columns.extend(("Landed", "First try"))
    return columns


def _cell_values(model: dict[str, Any]) -> dict[str, str]:
    cache = model.get("cache_hit_pct")
    median = model.get("median_call_seconds")
    rate = model.get("first_try_rate")
    return {
        "Model": str(model.get("model") or ""),
        "Calls": _number(model.get("calls")),
        "Input": _number(model.get("input_tokens")),
        "Output": _number(model.get("output_tokens")),
        "Cache hit": f"{_number(cache, 1)}%" if cache is not None else "—",
        "Tok/s": _number(model.get("output_tokens_per_second"), 1),
        "Avg call": f"{_number(median, 1)}s" if median is not None else "—",
        "Cost": _number(model.get("cost"), 2),
        "Landed": _number(model.get("landed")),
        "First try": f"{_number(float(rate) * 100, 1)}%" if rate is not None else "—",
    }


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
        self._build_table([])

    def update(self, content: Any) -> None:
        """Display the existing dashboard loading or error message."""
        self.query_one("#stats-summary", Static).update(str(content))

    def _build_table(self, models: list[dict[str, Any]]) -> None:
        table = self.query_one("#stats-models", DataTable)
        table.clear(columns=True)
        columns = _visible_columns(models)
        for column in columns:
            if column == "Model":
                table.add_column(column, key=column)
            else:
                table.add_column(Text(column, justify="right"), key=column)
        for model in models:
            values = _cell_values(model)
            table.add_row(
                values["Model"],
                *(Text(values[column], justify="right") for column in columns if column != "Model"),
            )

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
            f"{_number(totals.get('cost'), 2)} estimated cost")
        by_day = data.get("by_day") or []
        daily = _daily_text(by_day)
        if not by_day:
            daily += f"\nNo model usage recorded in the last {days} days."
        self.query_one("#stats-daily", Static).update(daily)

        self._build_table(data.get("models") or [])
        notes = data.get("notes") or []
        self.query_one("#stats-notes", Static).update("\n".join(str(note) for note in notes))
