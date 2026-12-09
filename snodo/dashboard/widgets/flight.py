"""In-flight plan tree rendered as stable, keyed table rows."""

from __future__ import annotations

from typing import Any

from textual.coordinate import Coordinate
from textual.message import Message
from rich.text import Text
from textual.widgets import DataTable


_UNKNOWN_PHASE = "unknown"


_GLYPHS = {
    "completed": "✓", "running": "▶", "in_progress": "▶",
    "pending": "·", "queued": "…", "failed": "✗", "errored": "✗",
    "blocked": "!", "cancelled": "−", "unmerged": "◇",
}


class FlightTree(DataTable):
    """In-flight plans and their task/validator details, updated by stable keys."""

    class TaskSelected(Message):
        def __init__(self, plan: str, task_id: str, facts: dict[str, Any]):
            super().__init__()
            self.plan, self.task_id, self.facts = plan, task_id, facts

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("cursor_type", "row")
        super().__init__(**kwargs)
        self._plans: list[dict[str, Any]] = []
        self._row_keys: dict[str, Any] = {}
        self._task_ids: dict[str, tuple[str, str, dict[str, Any]]] = {}
        self._filter = ""
        self.add_columns("Plan / task", "Queue", "Elapsed", "Progress / detail")

    def update(self, plans: list[dict[str, Any]]) -> None:  # type: ignore[override]
        """Synchronize snapshot plans without clearing the table."""
        self._plans = plans
        self._sync()

    def filter(self, text: str) -> None:
        """Show only plan/task/validator rows containing *text* (case-insensitive)."""
        self._filter = text.strip().casefold()
        self._sync()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key is not None:
            selection = self._task_ids.get(str(getattr(event.row_key, "value", event.row_key)))
            if selection:
                plan, task_id, facts = selection
                self.post_message(self.TaskSelected(plan, task_id, facts))

    def _sync(self) -> None:
        selected_key = None
        if self.row_count and self.cursor_row is not None:
            selected_key = self._row_locations.get_key(self.cursor_row)
        desired: dict[str, tuple[list[str], tuple[str, str, dict[str, Any]] | None]] = {}
        query = self._filter
        for plan in self._plans:
            name = str(plan.get("name", ""))
            plan_key = f"plan:{name}"
            tasks = plan.get("tasks", [])
            segments = plan.get("segments", [])
            theme = self.app.current_theme if self.is_mounted else None
            plan_status = str(plan.get("status") or _overall_status(segments))
            plan_line = [
                _plan_name(name, plan_status, theme), str(plan.get("queue") or "—"),
                _elapsed(plan.get("elapsed_seconds")),
                _bar(segments, theme, plan.get("completed"), plan.get("total")),
            ]
            desired[plan_key] = (plan_line, None)
            for task in tasks:
                task_id = str(task.get("id", ""))
                key = f"task:{name}:{task_id}"
                status = str(task.get("status", ""))
                phase = _display_phase(task.get("phase"))
                details = "  ".join(filter(None, [
                    f"wave {task['wave']}" if task.get("wave") is not None else None,
                    phase, str(task.get("note") or ""),
                ]))
                cells = [f"  {_GLYPHS.get(status, '?')} {task_id}", status,
                         _elapsed(task.get("elapsed_seconds")), details or "—"]
                facts = {
                    "status": status,
                    "wave": str(task.get("wave") if task.get("wave") is not None else "—"),
                    "phase": phase or "—",
                    "elapsed": _elapsed(task.get("elapsed_seconds")),
                    "validator_summary": ", ".join(
                        str(item.get("validator_id", "")) for item in task.get("validators", [])
                    ) or "—",
                    "job_id": task.get("job_id"),
                }
                desired[key] = (cells, (name, task_id, facts))
                for validator in task.get("validators", []):
                    values = [validator.get("validator_id"), validator.get("model"),
                              validator.get("decided_by"),
                              f"p={validator['probability']:g}" if validator.get("probability") is not None else None,
                              validator.get("state")]
                    text = "  ".join(str(value) for value in values if value is not None)
                    desired[f"validator:{name}:{task_id}:{validator.get('validator_id', '')}"] = (
                        [f"    {text}", "", "", ""], None)
        if query:
            matched_plans = {key.split(":", 1)[1] for key, (cells, _) in desired.items()
                             if key.startswith("plan:") and query in " ".join(cell.plain if isinstance(cell, Text) else str(cell) for cell in cells).casefold()}
            matched = {key for key, (cells, _) in desired.items() if query in " ".join(cell.plain if isinstance(cell, Text) else str(cell) for cell in cells).casefold()}
            for key in list(desired):
                plan_name = key.split(":")[1] if ":" in key else ""
                if key not in matched and plan_name not in matched_plans:
                    del desired[key]
        for key in list(self._row_keys):
            if key not in desired:
                self.remove_row(self._row_keys.pop(key))
                self._task_ids.pop(key, None)
        for key, (cells, task_id) in desired.items():
            if key not in self._row_keys:
                self._row_keys[key] = self.add_row(*cells, key=key)
            else:
                row_key = self._row_keys[key]
                existing = self.get_row(row_key)
                row = self.get_row_index(row_key)
                for index, value in enumerate(cells):
                    if existing[index] != value:
                        self.update_cell_at(Coordinate(row, index), value)
            if task_id:
                self._task_ids[key] = task_id
        if selected_key is not None and str(getattr(selected_key, "value", selected_key)) in self._row_keys:
            self.move_cursor(row=self.get_row_index(self._row_keys[str(getattr(selected_key, "value", selected_key))]), animate=False)


def _display_phase(value: Any) -> str | None:
    """Return a known phase for display, omitting empty and unknown values."""
    phase = str(value or "")
    return None if not phase.strip() or phase.casefold() == _UNKNOWN_PHASE else phase


def _elapsed(seconds: Any) -> str:
    if seconds is None:
        return "—"
    value = max(0, int(seconds))
    if value < 3600:
        return f"{value // 60}:{value % 60:02d}"
    hours, remainder = divmod(value, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"



_STATUS_STYLE = {
    "completed": ("■", "success"), "running": ("▶", "warning"),
    "in_progress": ("▶", "warning"), "pending": ("□", "text-muted"),
    "queued": ("□", "text-muted"), "failed": ("✗", "error"),
    "blocked": ("✗", "error"), "errored": ("✗", "error"),
}
_MAX_SEGMENTS = 24


def _theme_color(theme: Any, color_name: str) -> str:
    if theme is None:
        return {"success": "green", "warning": "yellow", "error": "red", "text-muted": "grey50"}.get(color_name, "white")
    attribute = "foreground" if color_name == "text-muted" else color_name
    color = getattr(theme, attribute, None)
    if color_name == "text-muted":
        color = getattr(theme, "variables", {}).get("text-muted", color)
    return str(color or "white")


def _overall_status(segments: list[dict[str, Any]]) -> str:
    statuses = [str(item.get("status", "pending")) for item in segments]
    for status in ("failed", "errored", "blocked", "running", "in_progress", "pending", "queued"):
        if status in statuses:
            return status
    return "completed" if statuses else "pending"


def _plan_name(name: str, status: str, theme: Any) -> Text:
    color_name = _STATUS_STYLE.get(status.casefold(), ("•", "text-muted"))[1]
    return Text.assemble(("● ", _theme_color(theme, color_name)), (name, "default"))


def _bar(segments: list[dict[str, Any]], theme: Any = None, completed: Any = None, total: Any = None) -> Text:
    """Render task statuses as colored glyphs, bounding very long plans."""
    if not segments:
        return Text("—", style="dim")
    drawn = segments
    if len(segments) > _MAX_SEGMENTS:
        buckets = []
        priority = {"failed": 5, "errored": 5, "blocked": 5, "running": 4, "in_progress": 4,
                    "pending": 2, "queued": 2, "completed": 1}
        for index in range(_MAX_SEGMENTS):
            start = index * len(segments) // _MAX_SEGMENTS
            end = (index + 1) * len(segments) // _MAX_SEGMENTS
            buckets.append(max(segments[start:end], key=lambda item: priority.get(str(item.get("status", "")), 3)))
        drawn = buckets
    result = Text()
    for segment in drawn:
        status = str(segment.get("status", "")).casefold()
        glyph, color_name = _STATUS_STYLE.get(status, ("?", "text-muted"))
        result.append(glyph, style=_theme_color(theme, color_name))
    if completed is not None and total is not None:
        result.append(f" {completed}/{total}")
    return result
