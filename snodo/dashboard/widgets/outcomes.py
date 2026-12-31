"""Theme-aware widgets for recent terminal outcomes and operator waits."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from rich.text import Text
from textual.coordinate import Coordinate
from textual.widgets import DataTable, Static

from snodo.dashboard.liveness import fmt_age
from snodo.dashboard.stop_words import BEING_SORTED_OUT, NEEDS_YOU, NOT_PICKED_UP


# These are presentation choices for existing outcome words only; no status is
# inferred or introduced by this widget.
_OUTCOME_THEME_COLOR = {
    "completed": "success",
    "merged": "success",
    "failed": "error",
    "errored": "error",
    "blocked": "warning",
    "unmerged": "warning",
    "cancelled": "text-muted",
}
_OUTCOME_GLYPH = {
    "completed": "✓",
    "merged": "✓",
    "failed": "✗",
    "errored": "✗",
    "blocked": "!",
    "unmerged": "◇",
    "cancelled": "−",
}


class OutcomesTable(DataTable):
    """Recent outcomes, synchronized by task id and recorded completion time."""

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("cursor_type", "row")
        super().__init__(**kwargs)
        self._row_keys: dict[str, Any] = {}
        self._outcomes: list[dict[str, Any]] = []
        self._filter = ""
        self.add_columns("Time", "Task", "Outcome", "Validator", "Duration", "Cost")

    def update(self, outcomes: list[dict[str, Any]]) -> None:  # type: ignore[override]
        """Apply snapshot rows without clearing, preserving cursor by stable key."""
        self._outcomes = list(outcomes)
        self._sync()

    def selected_outcome(self) -> dict[str, Any] | None:
        """Return the source outcome for the current row, if any."""
        if self.cursor_row is None:
            return None
        selected = self._row_locations.get_key(self.cursor_row)
        key = str(getattr(selected, "value", selected))
        for outcome in self._outcomes:
            task_id = str(outcome.get("task_id") or "")
            stamp = outcome.get("time")
            if f"{task_id}:{stamp if stamp is not None else 'none'}" == key:
                return outcome
        return None

    def filter(self, text: str) -> None:
        """Hide rows that do not contain *text* in any displayed field."""
        self._filter = text.strip().casefold()
        self._sync()

    def _sync(self) -> None:
        selected = self._row_locations.get_key(self.cursor_row) if self.row_count and self.cursor_row is not None else None
        desired: dict[str, list[Any]] = {}
        for outcome in self._outcomes:
            task_id = str(outcome.get("task_id") or "")
            stamp = outcome.get("time")
            key = f"{task_id}:{stamp if stamp is not None else 'none'}"
            theme = self.app.current_theme if self.is_mounted else None
            cells = _outcome_cells(outcome, theme)
            searchable = " ".join(str(cell) for cell in cells).casefold()
            if self._filter and self._filter not in searchable:
                continue
            desired[key] = cells

        for key in list(self._row_keys):
            if key not in desired:
                self.remove_row(self._row_keys.pop(key))

        for key, cells in desired.items():
            if key not in self._row_keys:
                self._row_keys[key] = self.add_row(*cells, key=key)
                continue
            row_key = self._row_keys[key]
            existing = self.get_row(row_key)
            row = self.get_row_index(row_key)
            for column, value in enumerate(cells):
                if existing[column] != value:
                    self.update_cell_at(Coordinate(row, column), value)

        if selected is not None:
            stable = str(getattr(selected, "value", selected))
            if stable in self._row_keys:
                self.move_cursor(row=self.get_row_index(self._row_keys[stable]), animate=False)


#: Longest request text shown in one waiting-strip entry before it is cut.
_MAX_REQUEST_TEXT = 80


def _is_request(item: dict[str, Any]) -> bool:
    return item.get("kind") == "request" or isinstance(item.get("text"), str)


def _cut_request_text(text: str) -> str:
    if len(text) <= _MAX_REQUEST_TEXT:
        return text
    return text[: _MAX_REQUEST_TEXT - 1] + "…"


class WaitingStrip(Static):
    """A compact amber-themed notice shown only while operator input is waiting."""

    DEFAULT_CSS = """
    WaitingStrip {
        height: 3;
        padding: 0 1;
        border: dashed $warning;
        color: $warning;
        background: $panel;
    }
    """

    def __init__(self, waiting: list[dict[str, Any]] | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        self._initial = waiting or []
        self.display = bool(self._initial)

    def on_mount(self) -> None:
        self.update(self._initial)

    def update(self, waiting: list[dict[str, Any]]) -> None:  # type: ignore[override]
        """Show requests, then waiting stops, or hide when empty.

        Request text is rendered as plain text, so bracketed markup stays as
        written rather than styling or disappearing.
        """
        if not waiting:
            self.display = False
            return
        self.display = True
        ordered = sorted(waiting, key=lambda item: (
            0 if _is_request(item) else 1,
            _waiting_order(str(item.get("label") or "")),
        ))
        parts = []
        for item in ordered:
            if _is_request(item):
                pieces = [str(item.get("label") or NEEDS_YOU)]
                asked_by = str(item.get("asked_by") or "")
                if asked_by:
                    pieces.append(asked_by)
                text = str(item.get("text") or "")
                if text:
                    pieces.append(_cut_request_text(text))
                pieces.append(fmt_age(_number(item.get("waited_seconds"))))
                command = item.get("command")
                if isinstance(command, str) and command:
                    pieces.append(command)
                parts.append(" · ".join(pieces))
                continue
            label = str(item.get("label") or "Waiting for operator")
            age = fmt_age(_number(item.get("waited_seconds")))
            task_id = str(item.get("task_id") or "")
            prefix = f"{task_id} " if task_id else ""
            parts.append(f"{prefix}{label} · {age}")
        line = f"{len(ordered)} waiting · " + "  ·  ".join(parts) + "  |  Enter opens it"
        super().update(Text(line))


def _waiting_order(label: str) -> int:
    return {
        NEEDS_YOU: 0,
        NOT_PICKED_UP: 1,
        BEING_SORTED_OUT: 2,
    }.get(label, 3)


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _outcome_cells(outcome: dict[str, Any], theme: Any = None) -> list[Any]:
    word = str(outcome.get("outcome") or "")
    normalized = word.casefold()
    glyph = _OUTCOME_GLYPH.get(normalized, "•")
    color_name = _OUTCOME_THEME_COLOR.get(normalized, "text")
    color = getattr(theme, color_name.replace("text-muted", "foreground"), None) if theme else None
    color = color or _theme_color(color_name)
    outcome_cell = Text(f"{glyph} {word}", style=color)
    return [
        _format_time(outcome.get("time")),
        str(outcome.get("task_id") or "—"),
        outcome_cell,
        outcome.get("validator") or _dim_dash(),
        _compact_duration(outcome.get("duration_seconds")),
        _compact_cost(outcome.get("cost")),
    ]


def _theme_color(name: str) -> str:
    """Resolve a semantic Textual theme color; retain a safe plain fallback."""
    # Theme colors are obtained at render time from the widget's app below when
    # mounted; these semantic defaults also keep standalone rendering robust.
    return {"success": "green", "error": "red", "warning": "yellow",
            "text-muted": "dim", "text": "white"}.get(name, "white")


def _dim_dash() -> Text:
    return Text("—", style="dim")


def _format_time(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return datetime.fromtimestamp(float(value)).strftime("%H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"


def _compact_duration(value: Any) -> str | Text:
    if value is None:
        return _dim_dash()
    seconds = max(0, float(value))
    if seconds < 60:
        return f"{seconds:.0f}s"
    if seconds < 3600:
        return f"{int(seconds // 60)}m{int(seconds % 60):02d}s"
    return f"{int(seconds // 3600)}h{int(seconds % 3600 // 60):02d}m"


def _compact_cost(value: Any) -> str | Text:
    if value is None:
        return _dim_dash()
    return f"${float(value):.2f}"
