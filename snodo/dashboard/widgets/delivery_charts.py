"""Theme-aware terminal charts for delivery landings and weekly velocity."""

from __future__ import annotations

from datetime import date
from typing import Any

from rich.text import Text
from textual.widgets import Static

_TYPES = ("feature", "defect", "debt", "risk", "unclassified")
_DEFAULT_COLORS = {
    "feature": "#45c6b0",
    "defect": "#e77878",
    "debt": "#e8b45b",
    "risk": "#75c995",
    "unclassified": "#9aa9a5",
}
_GLYPHS = {"feature": "█", "defect": "▓", "debt": "▒", "risk": "░", "unclassified": "·"}


def _as_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _colors(colors: dict[str, str] | None) -> dict[str, str]:
    return {**_DEFAULT_COLORS, **(colors or {})}


def render_landed_per_day(
    rows: list[dict[str, Any]], width: int, today: date | None = None,
    colors: dict[str, str] | None = None,
) -> Text:
    """Render aligned daily counts and proportional bars as styled Rich text."""
    if not rows:
        return Text("No landings in this window", style="dim")
    today = today or date.today()
    palette = _colors(colors)
    maximum = max((max(0, int(row.get("landed", 0) or 0)) for row in rows), default=0)
    label_width = max((len(str(row.get("date", ""))) for row in rows), default=0)
    label_width = min(max(label_width, 10), max(10, width // 2))
    count_width = max(1, len(str(maximum)))
    bar_width = max(1, width - label_width - count_width - 3)
    result = Text()
    for index, row in enumerate(rows):
        if index:
            result.append("\n")
        raw_date = str(row.get("date", ""))
        parsed = _as_date(raw_date)
        label = f"{parsed:%a %Y-%m-%d}" if parsed else raw_date
        count = max(0, int(row.get("landed", 0) or 0))
        filled = min(bar_width, round(count / maximum * bar_width)) if maximum else 0
        line = Text()
        line.append(f"{label:<{label_width}} ")
        line.append("█" * filled, style=palette["feature"])
        line.append(" " * (bar_width - filled))
        line.append(f" {count:>{count_width}}")
        if parsed == today:
            line.stylize("bold")
        result.append(line)
    return result


def render_velocity(
    weeks: list[dict[str, Any]], width: int,
    colors: dict[str, str] | None = None,
) -> Text:
    """Render stacked weekly work-type bars followed by a colored legend."""
    if not weeks:
        return Text("No landings in this window", style="dim")
    palette = _colors(colors)
    result = Text()
    for index, week in enumerate(weeks):
        if index:
            result.append("\n")
        label = str(week.get("week_start", "Week"))
        counts = {kind: max(0, int(week.get(kind, 0) or 0)) for kind in _TYPES}
        total = sum(counts.values())
        bar_width = max(1, width - len(label) - len(str(total)) - 3)
        target = min(bar_width, round(total / max(1, max(
            sum(max(0, int(item.get(kind, 0) or 0)) for kind in _TYPES) for item in weeks
        )) * bar_width))
        result.append(f"{label} ")
        remaining = target
        for kind in _TYPES:
            segment = round(counts[kind] / total * target) if total else 0
            segment = min(segment, remaining)
            result.append(_GLYPHS[kind] * segment, style=palette[kind])
            remaining -= segment
        result.append(" " * max(0, bar_width - target))
        result.append(f" {total}")
    result.append("\n")
    for index, kind in enumerate(_TYPES):
        if index:
            result.append("  ")
        result.append(_GLYPHS[kind] + " " + kind, style=palette[kind])
    return result


class _DeliveryChart(Static):
    """Base widget that avoids repainting identical chart content."""

    DEFAULT_CSS = "_DeliveryChart { height: auto; }"

    def _update_content(self, content: Text) -> None:
        if content != getattr(self, "_last_content", None):
            self._last_content = content.copy()
            self.update(content)

    def _theme_colors(self) -> dict[str, str]:
        theme = self.app.current_theme
        return {
            "feature": theme.primary,
            "defect": theme.error,
            "debt": theme.warning,
            "risk": theme.success,
            "unclassified": theme.variables.get("text-muted", theme.foreground),
        }


class LandedPerDay(_DeliveryChart):
    """Daily landed counts with today's row emphasized."""

    def update_data(self, data: dict[str, Any]) -> None:
        rows = data.get("landed_by_day") or data.get("by_day") or []
        width = self.size.width or 80
        self._update_content(render_landed_per_day(rows, width, date.today(), self._theme_colors()))


class VelocityByWeek(_DeliveryChart):
    """Weekly stacked delivery volume by work type."""

    def update_data(self, data: dict[str, Any]) -> None:
        totals = data.get("totals") or {}
        weeks = totals.get("by_week") or data.get("by_week") or []
        self._update_content(render_velocity(weeks, self.size.width or 80, self._theme_colors()))
