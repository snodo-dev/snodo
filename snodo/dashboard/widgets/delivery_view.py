"""Text rendering for the terminal dashboard's Delivery view."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from snodo.dashboard.widgets.delivery_cards import DeliveryCards
from snodo.dashboard.widgets.delivery_charts import LandedPerDay, VelocityByWeek


_TYPES = ("feature", "defect", "debt", "risk", "unclassified")
_GLYPHS = {"feature": "█", "defect": "▓", "debt": "▒", "risk": "░", "unclassified": "·"}


def _duration(seconds: Any) -> str:
    if seconds is None:
        return "n/a"
    value = max(0, float(seconds))
    if value < 60:
        return f"{round(value)} sec"
    if value < 3600:
        return f"{round(value / 60)} min"
    return f"{value / 3600:.1f} hr"


def _rate(value: Any) -> str:
    try:
        return f"{round(float(value) * 100)}%" if value is not None else "n/a"
    except (TypeError, ValueError):
        return "n/a"


def _lead_sentence(data: dict[str, Any]) -> str:
    totals = data.get("totals") or {}
    days = data.get("window_days", 7)
    projects = data.get("projects") or []
    landed = totals.get("landed", "n/a")
    median = totals.get("median_flow_seconds")
    first_try = totals.get("first_try_rate")
    if median is not None:
        summary = f"{landed} tasks landed in the last {days} days, typically in {_duration(median)}"
        if first_try is not None:
            summary += f", {_rate(first_try)} on the first try"
        return summary + "."
    if first_try is not None:
        return f"{landed} tasks landed in the last {days} days, {_rate(first_try)} on the first try."
    return f"{landed} tasks landed in the last {days} days across {len(projects)} projects."


def render_delivery(data: dict[str, Any]) -> str:
    """Return readable dashboard text for a ``build_delivery`` result."""
    totals = data.get("totals") or {}
    days = data.get("window_days", 7)
    landed = totals.get("landed", "n/a")
    median = totals.get("median_flow_seconds")
    summary = _lead_sentence(data)
    lines = [f"Delivery · {days}d", summary]
    not_main = totals.get("plans_not_in_main", 0)
    if not_main:
        lines.append(f"{not_main} {'plan' if not_main == 1 else 'plans'} not in main yet")
    lines.extend(("", "Flow velocity", f"{landed}  ·  How much work is getting done"))
    lines.extend(("Flow time", f"{_duration(median)}  ·  Start to landed"))
    lines.extend(("Flow efficiency", f"{_rate(totals.get('efficiency'))}  ·  Share of flow time not spent on rework"))
    lines.extend(("Flow load", f"{totals.get('flow_load', 'n/a')}  ·  Items started and not yet landed"))
    by_type = totals.get("by_type") or {}
    classified = {kind: int((by_type.get(kind) or {}).get("landed", 0) or 0) for kind in _TYPES[:-1]}
    if not any(classified.values()) and totals.get("unclassified"):
        classified["unclassified"] = int(totals["unclassified"])
    total_classified = sum(classified.values())
    leading = max(classified, key=classified.get) if total_classified else None
    distribution = f"{round(classified[leading] / total_classified * 100)}% {leading}s" if leading else "n/a"
    lines.extend(("Flow distribution", f"{distribution}  ·  The mix of work that landed"))
    lines.extend(("", "Landed per day"))
    by_day = data.get("by_day") or []
    max_day = max((int(row.get("landed", 0) or 0) for row in by_day), default=0)
    if not by_day:
        lines.append("No landed work in this window")
    else:
        for row in by_day:
            count = int(row.get("landed", 0) or 0)
            bar = "█" * (round(count / max_day * 8) if max_day else 0)
            label = str(row.get("date", ""))
            lines.append(f"{count:>3} {bar:<8} {label[5:] if len(label) >= 10 else label}")
    lines.extend(("", "Velocity by week"))
    weekly = totals.get("by_week") or data.get("by_week") or []
    if not weekly:
        lines.append("No weekly data")
    for week in weekly:
        parts = []
        for kind in _TYPES:
            count = int(week.get(kind, 0) or 0)
            if count:
                parts.append(f"[{kind}]{_GLYPHS[kind] * min(count, 20)}")
        lines.append(f"{week.get('week_start', 'Week')}: {''.join(parts) or '—'}")
    return "\n".join(lines)


class DeliveryView(VerticalScroll):
    """Scrollable composition of the terminal dashboard's Delivery widgets."""

    DEFAULT_CSS = "DeliveryView { height: 1fr; } DeliveryView #delivery-hint { color: $text-muted; }"

    def compose(self) -> ComposeResult:
        yield Static("", id="delivery-lead")
        yield DeliveryCards(id="delivery-cards")
        yield Static("Landed per day", classes="delivery-section-title")
        yield LandedPerDay(id="delivery-landed-chart")
        yield Static("Velocity by week", classes="delivery-section-title")
        yield VelocityByWeek(id="delivery-velocity-chart")
        yield Static("", id="delivery-hint")
        yield Static("", id="delivery-loading")

    def update(self, content: Any) -> None:
        """Show a transient loading message in place of the composed content."""
        if not self.is_mounted:
            return
        for widget in self.children:
            widget.display = widget.id == "delivery-loading"
        self.query_one("#delivery-loading", Static).update(str(content))

    def update_data(self, data: dict[str, Any]) -> None:
        """Populate the lead, cards, charts, and window hint in place."""
        if not self.is_mounted:
            return
        for widget in self.children:
            widget.display = widget.id != "delivery-loading"
        self.query_one("#delivery-lead", Static).update(_lead_sentence(data))
        self.query_one("#delivery-cards", DeliveryCards).update_data(data)
        self.query_one("#delivery-landed-chart", LandedPerDay).update_data(data)
        self.query_one("#delivery-velocity-chart", VelocityByWeek).update_data(data)
        days = data.get("window_days", 7)
        self.query_one("#delivery-hint", Static).update(f"{days} days · press w for 30 and 90")
