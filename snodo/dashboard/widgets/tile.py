"""Compact, theme-aware widgets for dashboard state and metric snapshots."""

from collections.abc import Sequence
from typing import Any

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Sparkline, Static


class StateChip(Horizontal):
    """Display a supplied state label and its explanatory detail in place."""

    DEFAULT_CSS = """
    StateChip {
        height: 3;
        align: left middle;
    }
    StateChip .state-label {
        width: auto;
        min-width: 8;
        height: 3;
        padding: 0 1;
        content-align: center middle;
        border: round $primary;
        background: $panel;
        text-style: bold;
    }
    StateChip .state-detail {
        width: 1fr;
        height: 1;
        margin-left: 1;
        color: $text-muted;
        content-align: left middle;
    }
    StateChip.idle .state-label { border: round $surface; }
    StateChip.running .state-label { border: round $primary; }
    StateChip.waiting .state-label { border: round $warning; }
    """

    def __init__(self, data: dict[str, str] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._initial = data or {"label": "Idle", "detail": ""}

    def compose(self) -> ComposeResult:
        yield Static("", classes="state-label", id="state-label")
        yield Static("", classes="state-detail", id="state-detail")

    def on_mount(self) -> None:
        self.update(self._initial)

    def update(self, data: dict[str, str]) -> None:
        """Update label and detail without replacing either child widget."""
        label = str(data.get("label") or "—")
        detail = data.get("detail") or "—"
        if self.is_mounted:
            self.query_one("#state-label", Static).update(label)
            self.query_one("#state-detail", Static).update(detail)
        normalized = label.casefold()
        self.set_classes(
            "waiting" if normalized == "waiting on you" else
            "running" if normalized == "running" else "idle"
        )


class MetricTile(Vertical):
    """Show one metric and optionally a small series sparkline.

    ``update`` accepts a ``Tile`` snapshot (``value`` and ``note``) and an
    optional sequence of ``HourPoint`` records. Metric values are formatted for
    display without changing the underlying snapshot data.
    """

    DEFAULT_CSS = """
    MetricTile {
        height: auto;
        min-height: 6;
        padding: 0 1;
        border: round $panel;
        background: $surface;
    }
    MetricTile .tile-title { color: $text-muted; height: 1; }
    MetricTile .tile-value { text-style: bold; height: 1; }
    MetricTile .tile-note { color: $text-muted; height: 1; }
    MetricTile Sparkline { height: 2; display: none; }
    MetricTile Sparkline.visible { display: block; }
    """

    def __init__(self, title: str, data: dict[str, Any] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.title = title
        self._initial = data or {"value": None, "note": None}

    def compose(self) -> ComposeResult:
        yield Static(self.title, classes="tile-title")
        yield Static("", classes="tile-value", id="tile-value")
        yield Static("", classes="tile-note", id="tile-note")
        yield Sparkline([], id="tile-sparkline")

    def on_mount(self) -> None:
        self.update(self._initial)

    def update(
        self,
        data: dict[str, Any],
        series: Sequence[dict[str, Any] | int | float | None] | None = None,
    ) -> None:
        """Refresh displayed content in place; ``None`` values use a dim dash."""
        value = data.get("value")
        if value is None:
            headline = "[dim]—[/]"
        elif self.title == "First try":
            if isinstance(value, float):
                number = f"{value:.2f}" if not value.is_integer() else f"{value:g}"
            else:
                number = str(value)
            headline = f"{number}%"
        elif self.title == "Cost" and isinstance(value, float) and not value.is_integer():
            headline = f"{value:.2f}"
        else:
            headline = str(value)
        note = data.get("note")
        note_text = "[dim]—[/]" if note is None else str(note)
        if self.is_mounted:
            self.query_one("#tile-value", Static).update(headline)
            self.query_one("#tile-note", Static).update(note_text)
            sparkline = self.query_one("#tile-sparkline", Sparkline)
            values = [
                item if isinstance(item, (int, float)) else item.get("landed")
                for item in (series or [])
                if item is None or isinstance(item, (int, float)) or isinstance(item, dict)
            ]
            values = [item for item in values if item is not None]
            sparkline.data = values
            sparkline.set_class(bool(values), "visible")
