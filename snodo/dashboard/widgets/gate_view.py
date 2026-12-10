"""Action-oriented view of validator send-backs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from rich.text import Text
from textual.coordinate import Coordinate
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import DataTable, Static


def gate_row_key(record: dict[str, Any], index: int | None = None) -> str:
    """Return the key used to identify a Gate record in its table."""
    plan = record.get("plan") or record.get("plan_name") or ""
    task_id = record.get("task_id") or ""
    if not plan and not task_id and index is not None:
        return f"row:{index}"
    if not plan and not task_id:
        return ""
    return f"{plan}:{task_id}"


class GateView(Vertical):
    """Lead with actionable send-backs and keep resolved records optional."""

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        self._records: list[dict[str, Any]] = []
        self._validators: list[dict[str, Any]] = []
        self._show_all = False

    def compose(self) -> ComposeResult:
        yield Static("Nothing needs action", id="gate-headline")
        yield DataTable(id="gate-table", cursor_type="row")
        yield Static("", id="gate-hint")
        yield Static("", id="gate-validators")

    def on_mount(self) -> None:
        table = self.query_one("#gate-table", DataTable)
        table.add_columns("When", "Task", "Plan", "Validator", "Resolution")

    def selected_key(self) -> str | None:
        table = self.query_one("#gate-table", DataTable)
        if table.cursor_row is None or not table.row_count:
            return None
        cell = table.coordinate_to_cell_key(Coordinate(table.cursor_row, 0))
        if cell is None:
            return None
        key = cell.row_key
        return str(getattr(key, "value", key))

    def update(self, section: dict[str, Any]) -> None:  # type: ignore[override]
        gates = section.get("gates", section)
        self._records = list(gates.get("records") or [])
        self._validators = list(gates.get("by_validator") or [])
        self._sync_view()

    def toggle_all(self) -> None:
        self._show_all = not self._show_all
        self._sync_view()

    def _sync_view(self) -> None:
        records = self._records
        priority = {"needs_action": 0, "pending": 1}
        records = sorted(records, key=lambda record: (priority.get(record.get("resolution"), 2), str(record.get("time") or "")), reverse=False)
        open_records = [r for r in records if r.get("resolution") in priority or not r.get("resolution")]
        shown = records if self._show_all else open_records
        count = sum(record.get("resolution") == "needs_action" for record in records)
        headline = self.query_one("#gate-headline", Static)
        headline.update(Text(f"Needs action: {count}" if count else "Nothing needs action", style="$warning" if count else "$success"))

        table = self.query_one("#gate-table", DataTable)
        selected = self.selected_key()
        desired = [(r, gate_row_key(r, index)) for index, r in enumerate(shown)]
        table.clear()
        for record, key in desired:
            resolution = str(record.get("resolution") or "pending")
            style = {"needs_action": "$warning", "landed_after_retry": "$success", "obsolete": "dim", "pending": "dim"}.get(resolution, "dim")
            time_value = str(record.get("time") or "")
            time_cell = Text(f"{_relative_age(time_value)} ({time_value})" if time_value else "—")
            table.add_row(time_cell, str(record.get("task_id") or "—"), str(record.get("plan") or record.get("plan_name") or "—"), str(record.get("stopping_validator") or "—"), Text(resolution.replace("_", " "), style=style), key=key)
        hidden = max(0, len(records) - len(open_records))
        hint = f"{hidden} resolved or obsolete hidden - press a to show all" if not self._show_all else "Showing all send-backs - press a to show open items"
        self.query_one("#gate-hint", Static).update(hint)
        self.query_one("#gate-validators", Static).update(_validator_text(self._validators))
        if selected:
            for index, (_, key) in enumerate(desired):
                if key == selected:
                    table.move_cursor(row=index, animate=False)
                    break


def _validator_text(validators: list[dict[str, Any]]) -> Text:
    text = Text("Validators caught\n", style="bold")
    maximum = max((int(item.get("count") or 0) for item in validators), default=0)
    if not validators:
        text.append("  —")
    for item in validators:
        count = int(item.get("count") or 0)
        text.append(f"  {item.get('validator') or '—':<20} {'▰' * (round(count / maximum * 16) if maximum else 0)} {count}\n")
    return text


def _relative_age(value: Any) -> str:
    if not value:
        return "—"
    try:
        updated = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        seconds = max(0, (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return "—"
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    if seconds <= 30 * 86400:
        return f"{int(seconds // 86400)}d ago"
    return updated.strftime("%b %-d")
