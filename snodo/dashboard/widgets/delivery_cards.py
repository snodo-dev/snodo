"""Headline metric cards for the terminal dashboard's Delivery tab."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.containers import Grid, Vertical
from textual.widgets import Static


def _duration(seconds: Any) -> str:
    """Format a flow duration compactly for a card headline."""
    if seconds is None:
        return "—"
    value = max(0.0, float(seconds))
    if value < 60:
        return f"{round(value)}s"
    if value < 3600:
        return f"{round(value / 60)}m"
    return f"{value / 3600:.1f}h"


def _rate(value: Any) -> str:
    """Format a fractional rate as a whole percentage."""
    if value is None:
        return "—"
    try:
        return f"{round(float(value) * 100)}%"
    except (TypeError, ValueError):
        return "—"


def delivery_cards(data: dict[str, Any]) -> list[dict[str, str]]:
    """Return labelled presentation data without deriving new metrics."""
    totals = data.get("totals") or {}
    days = data.get("window_days", 7)

    def value(key: str) -> str:
        item = totals.get(key)
        return "—" if item is None else str(item)

    return [
        {"label": "Landed", "value": value("landed"), "note": f"tasks landed in the last {days} days", "tone": "success"},
        {"label": "Typical flow time", "value": _duration(totals.get("median_flow_seconds")), "note": "time from start to landed", "tone": "primary"},
        {"label": "First try", "value": _rate(totals.get("first_try_rate")), "note": "landed on the first try", "tone": "success"},
        {"label": "Efficiency", "value": _rate(totals.get("efficiency")), "note": "share of flow time not spent on rework", "tone": "primary"},
        {"label": "Flow load", "value": value("flow_load"), "note": "tasks started and not landed yet", "tone": "warning"},
        {"label": "Not in main yet", "value": value("plans_not_in_main"), "note": "plans not merged into main", "tone": "warning"},
    ]


class DeliveryCards(Grid):
    """Responsive row of Delivery metric cards with in-place data updates."""

    DEFAULT_CSS = """
    DeliveryCards { grid-size: 2; grid-columns: 1fr 1fr; grid-gutter: 1; height: auto; }
    DeliveryCards .delivery-card { height: 5; padding: 0 1; border: round $panel; background: $surface; }
    DeliveryCards .delivery-label { color: $text-muted; height: 1; }
    DeliveryCards .delivery-value { text-style: bold; height: 1; }
    DeliveryCards .delivery-note { color: $text-muted; height: 1; }
    DeliveryCards .tone-success { border: round $success; }
    DeliveryCards .tone-warning { border: round $warning; }
    DeliveryCards .tone-primary { border: round $primary; }
    """

    def __init__(self, data: dict[str, Any] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._data = data or {}

    def compose(self) -> ComposeResult:
        for index, card in enumerate(delivery_cards(self._data)):
            yield Vertical(
                Static(card["label"], classes="delivery-label"),
                Static(card["value"], classes="delivery-value"),
                Static(card["note"], classes="delivery-note"),
                classes=f"delivery-card tone-{card['tone']}",
                id=f"delivery-card-{index}",
            )

    def update_data(self, data: dict[str, Any]) -> None:
        """Refresh each mounted card while preserving the widget tree."""
        self._data = data
        if not self.is_mounted:
            return
        for index, card in enumerate(delivery_cards(data)):
            widget = self.query_one(f"#delivery-card-{index}")
            widget.query_one(".delivery-label", Static).update(card["label"])
            widget.query_one(".delivery-value", Static).update(card["value"])
            widget.query_one(".delivery-note", Static).update(card["note"])
