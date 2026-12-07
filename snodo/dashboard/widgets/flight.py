"""In-flight plan tree rendered as stable, keyed table rows."""

from __future__ import annotations

from typing import Any

from textual.coordinate import Coordinate
from textual.message import Message
from textual.widgets import DataTable, Static


_GLYPHS = {
    "completed": "✓", "running": "▶", "in_progress": "▶",
    "pending": "·", "queued": "…", "failed": "✗", "errored": "✗",
    "blocked": "!", "cancelled": "−", "unmerged": "◇",
}


class SegmentedBar(Static):
    """A compact, glyph-coded status segment for each task."""

    DEFAULT_CSS = "SegmentedBar { color: $text; height: 1; }"

    def __init__(self, segments: list[dict[str, Any]] | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        self.segments = segments or []
        self.update(self._render_segments())

    def set_segments(self, segments: list[dict[str, Any]]) -> None:
        self.segments = segments
        self.update(self._render_segments())

    def _render_segments(self) -> str:
        return "[dim][" + "[/][text]".join(
            _GLYPHS.get(str(segment.get("status", "")), "?") for segment in self.segments
        ) + "][/]" if self.segments else "—"


class FlightTree(DataTable):
    """In-flight plans and their task/validator details, updated by stable keys."""

    class TaskSelected(Message):
        def __init__(self, task_id: str):
            super().__init__()
            self.task_id = task_id

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("cursor_type", "row")
        super().__init__(**kwargs)
        self._plans: list[dict[str, Any]] = []
        self._row_keys: dict[str, Any] = {}
        self._task_ids: dict[str, str] = {}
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
            task_id = self._task_ids.get(str(getattr(event.row_key, "value", event.row_key)))
            if task_id:
                self.post_message(self.TaskSelected(task_id))

    def _sync(self) -> None:
        selected_key = None
        if self.row_count and self.cursor_row is not None:
            selected_key = self._row_locations.get_key(self.cursor_row)
        desired: dict[str, tuple[list[str], str | None]] = {}
        query = self._filter
        for plan in self._plans:
            name = str(plan.get("name", ""))
            plan_key = f"plan:{name}"
            tasks = plan.get("tasks", [])
            plan_line = [name, str(plan.get("queue") or "—"), _elapsed(plan.get("elapsed_seconds")), _bar(plan.get("segments", []))]
            desired[plan_key] = (plan_line, None)
            for task in tasks:
                task_id = str(task.get("id", ""))
                key = f"task:{name}:{task_id}"
                status = str(task.get("status", ""))
                details = "  ".join(filter(None, [
                    f"wave {task['wave']}" if task.get("wave") is not None else None,
                    str(task.get("phase") or ""), str(task.get("note") or ""),
                ]))
                cells = [f"  {_GLYPHS.get(status, '?')} {task_id}", status,
                         _elapsed(task.get("elapsed_seconds")), details or "—"]
                desired[key] = (cells, task_id)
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
                             if key.startswith("plan:") and query in " ".join(cells).casefold()}
            matched = {key for key, (cells, _) in desired.items() if query in " ".join(cells).casefold()}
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


def _elapsed(seconds: Any) -> str:
    if seconds is None:
        return "—"
    value = max(0, int(seconds))
    return f"{value // 60}:{value % 60:02d}"


def _bar(segments: list[dict[str, Any]]) -> str:
    return "[" + "".join(_GLYPHS.get(str(item.get("status", "")), "?") for item in segments) + "]" if segments else "—"
