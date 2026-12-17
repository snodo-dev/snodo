"""Compact Rich table rendering for task model usage summaries."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rich import box
from rich.table import Table

_DASH = "—"


def _number(value: Any) -> str:
    return _DASH if value is None else f"{value:,}"


def _seconds(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return _DASH
    return f"{value:.1f}s"


def usage_table(summary: Mapping[str, Any]) -> Table:
    """Build a display-only table from a ``summarize_usage`` result."""
    table = Table(
        box=box.SIMPLE_HEAD,
        caption=(
            "R reported by the provider · C calculated from model time"
            " · wall time is not used for rates"
        ),
        show_edge=False,
        pad_edge=False,
        expand=False,
    )
    model_rows = list(summary.get("model_rows", []))
    show_models = any(row.get("model") for row in model_rows)
    table.add_column("Role", no_wrap=True)
    if show_models:
        table.add_column("Model", no_wrap=True)
    for label in (
        "Calls",
        "Input tokens",
        "Output tokens",
        "Model time",
        "Wall time",
        "Output tok/s",
    ):
        table.add_column(label, justify="right", no_wrap=True)

    rows = model_rows if show_models else list(summary.get("rows", []))
    total = summary.get("total")
    for row in rows:
        cells = _cells(row)
        if show_models:
            cells = (cells[0], str(row.get("model") or _DASH), *cells[1:])
        table.add_row(*cells)
    if total is not None:
        table.add_section()
        cells = _cells(total)
        if show_models:
            cells = (cells[0], _DASH, *cells[1:])
        table.add_row(*cells, style="bold")
    return table


def _cells(row: Mapping[str, Any]) -> tuple[str, ...]:
    rate = row.get("output_tokens_per_second")
    source = row.get("rate_source")
    rate_text = _DASH if rate is None else f"{rate:.1f} {'R' if source == 'reported' else 'C'}"
    return (
        str(row.get("role", _DASH)),
        _number(row.get("calls")),
        _number(row.get("input_tokens")),
        _number(row.get("output_tokens")),
        _seconds(row.get("time_seconds")),
        _seconds(row.get("wall_time_seconds")),
        rate_text,
    )
