"""Compact plan and delivery-history widgets for the terminal dashboard."""

from __future__ import annotations

from typing import Any

from rich.text import Text
from textual.coordinate import Coordinate
from textual.widgets import DataTable, Static


def _dash() -> Text:
    return Text("—", style="dim")


class PlansTable(DataTable):
    """Plan progress, synchronized by plan name with optional text filtering."""

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("cursor_type", "row")
        super().__init__(**kwargs)
        self._keys: dict[str, Any] = {}
        self._plans: list[dict[str, Any]] = []
        self._filter = ""
        self._columns_ready = False

    def on_mount(self) -> None:
        if not self._columns_ready:
            self.add_columns("Plan", "Progress", "Delivery", "Last updated")
            self._columns_ready = True

    def update(self, plans: list[dict[str, Any]]) -> None:  # type: ignore[override]
        self._plans = list(plans)
        self._sync()

    def filter(self, text: str) -> None:
        self._filter = text.strip().casefold()
        self._sync()

    def _sync(self) -> None:
        selected = self._row_locations.get_key(self.cursor_row) if self.row_count and self.cursor_row is not None else None
        desired: dict[str, list[Any]] = {}
        for plan in self._plans:
            name = str(plan.get("name") or "")
            tasks = plan.get("tasks") or {}
            if isinstance(tasks, dict):
                total = len(tasks)
                done = sum(status in ("completed", "merged") for status in tasks.values())
            else:
                total = len(tasks)
                done = sum(task.get("status") in ("completed", "merged") for task in tasks)
            fraction = f"{done}/{total}"
            bar = "━" * min(10, round(done / total * 10)) + "─" * (10 - min(10, round(done / total * 10))) if total else "──────────"
            progress = f"{bar} {fraction}"
            cells = [name or _dash(), progress, plan.get("delivery") or _dash(), plan.get("last_updated") or _dash()]
            if self._filter and self._filter not in " ".join(str(cell) for cell in cells).casefold():
                continue
            desired[name] = cells
        for key in list(self._keys):
            if key not in desired:
                self.remove_row(self._keys.pop(key))
        for key, cells in desired.items():
            if key not in self._keys:
                self._keys[key] = self.add_row(*cells, key=key)
                continue
            row_key = self._keys[key]
            old = self.get_row(row_key)
            row = self.get_row_index(row_key)
            for column, value in enumerate(cells):
                if old[column] != value:
                    self.update_cell_at(Coordinate(row, column), value)
        if selected is not None:
            stable = str(getattr(selected, "value", selected))
            if stable in self._keys:
                self.move_cursor(row=self.get_row_index(self._keys[stable]), animate=False)


class HistoryView(Static):
    """Delivery summary, validator send-backs, and newest gate records."""

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        self._delivery: dict[str, Any] = {}
        self._gates: dict[str, Any] = {}
        self._rendered = None

    def update(self, section: dict[str, Any]) -> None:  # type: ignore[override]
        # Accept either the combined snapshot or one history section at a time.
        if "delivery" in section or "gates" in section:
            delivery = section.get("delivery", self._delivery)
            gates = section.get("gates", self._gates)
        elif "median_flow_seconds" in section:
            delivery, gates = section, self._gates
        else:
            delivery, gates = self._delivery, section
        self._delivery, self._gates = dict(delivery), dict(gates)
        rendered = self._content()
        if rendered != self._rendered:
            self._rendered = rendered
            super().update(rendered)

    def _content(self) -> Text:
        delivery, gates = self._delivery, self._gates
        validators = gates.get("by_validator") or []
        records = gates.get("records") or []
        if not delivery and not gates:
            return Text("No history yet.")
        text = Text()
        text.append("Delivery\n", style="bold")
        cards = [
            ("Landed", delivery.get("landed")),
            ("Typical flow time", _duration(delivery.get("median_flow_seconds"))),
            ("First try", _percent(delivery.get("first_try_rate"))),
            ("Efficiency", _percent(delivery.get("efficiency"))),
        ]
        text.append("  " + "   ·   ".join(f"{label}: {value if value is not None else '—'}" for label, value in cards) + "\n\n")
        text.append("Validators caught\n", style="bold")
        maximum = max((int(item.get("count") or 0) for item in validators), default=0)
        if not validators:
            text.append("  —\n")
        for item in validators:
            count = int(item.get("count") or 0)
            text.append(f"  {item.get('validator') or '—':<20} {'▰' * (round(count / maximum * 16) if maximum else 0)} {count}\n")
        text.append("\nNewest send-backs\n", style="bold")
        if not records:
            text.append("  —\n")
        for record in records:
            text.append(f"  {record.get('time') or '—'}  {record.get('task_id') or '—'}  {record.get('stopping_validator') or '—'}  {record.get('outcome') or '—'}\n")
        return text


def _duration(value: Any) -> str | None:
    if value is None:
        return None
    seconds = max(0, float(value))
    return f"{seconds / 3600:.1f}h" if seconds >= 3600 else f"{seconds / 60:.0f}m" if seconds >= 60 else f"{seconds:.0f}s"


def _percent(value: Any) -> str | None:
    return None if value is None else f"{float(value) * 100:.0f}%"
