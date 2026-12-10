"""Compact Rich table rendering for task model usage summaries."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rich import box
from rich.table import Table


def _number(value: Any) -> str:
    return "—" if value is None else f"{value:,}"


def usage_table(summary: Mapping[str, Any]) -> Table:
    """Build a display-only table from a ``summarize_usage`` result."""
    table = Table(
        box=box.SIMPLE_HEAD,
        caption="R reported by the provider · C calculated from model time",
        show_edge=False,
        pad_edge=False,
        expand=False,
    )
    table.add_column("Role", no_wrap=True)
    for label in ("Calls", "Input tokens", "Output tokens", "Model time", "Output tok/s"):
        table.add_column(label, justify="right", no_wrap=True)

    rows = list(summary.get("rows", []))
    total = summary.get("total")
    for row in rows:
        table.add_row(*_cells(row))
    if total is not None:
        table.add_section()
        table.add_row(*_cells(total), style="bold")
    return table


def _cells(row: Mapping[str, Any]) -> tuple[str, ...]:
    seconds = row.get("time_seconds")
    rate = row.get("output_tokens_per_second")
    source = row.get("rate_source")
    rate_text = "—" if rate is None else f"{rate:.1f} {'R' if source == 'reported' else 'C'}"
    time_text = "—" if seconds is None else f"{seconds:.1f}s"
    return (
        str(row.get("role", "—")),
        _number(row.get("calls")),
        _number(row.get("input_tokens")),
        _number(row.get("output_tokens")),
        time_text,
        rate_text,
    )
