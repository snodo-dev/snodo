"""Compact plan and delivery-history widgets for the terminal dashboard."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from rich.text import Text
from textual.coordinate import Coordinate
from textual.widgets import DataTable, Static

from snodo.dashboard.widgets.flight import _GLYPHS


def _dash() -> Text:
    return Text("—", style="dim")


def _relative_age(value: Any) -> str | Text:
    if not value:
        return _dash()
    try:
        updated = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        seconds = max(0, (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return _dash()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    if seconds <= 30 * 86400:
        return f"{int(seconds // 86400)}d ago"
    return updated.strftime("%b %-d")


class PlansTable(DataTable):
    """Plan progress with expandable wave and task rows."""
    def __init__(self, **kwargs: Any):
        kwargs.setdefault("cursor_type", "row")
        super().__init__(**kwargs)
        self._keys: dict[str, Any] = {}
        self._plans: list[dict[str, Any]] = []
        self._filter = ""
        self._columns_ready = False
        self._expanded_plans: set[str] = set()
        self._expanded_waves: set[tuple[str, str]] = set()

    def on_mount(self) -> None:
        if not self._columns_ready:
            self.add_columns("Plan", "Progress", "Delivery", "Queue", "Last updated")
            self._columns_ready = True

    def update(self, plans: list[dict[str, Any]]) -> None:  # type: ignore[override]
        self._plans = list(plans)
        self._sync()

    def selected_key(self) -> str | None:
        """Return the key of the row under the cursor, if there is one."""
        if self.cursor_row is None or not self.row_count:
            return None
        cell_key = self.coordinate_to_cell_key(Coordinate(self.cursor_row, 0))
        if cell_key is None:
            return None
        row_key = cell_key.row_key
        return str(getattr(row_key, "value", row_key))

    def selected_plan(self) -> dict[str, Any] | None:
        """Return the plan associated with the selected plan, wave, or task row."""
        key = self.selected_key()
        if key is None:
            return None
        for plan in self._plans:
            name = str(plan.get("name") or "")
            if key in (f"plan:{name}",) or key.startswith((f"wave:{name}:", f"task:{name}:")):
                return plan
        return None

    def filter(self, text: str) -> None:
        self._filter = text.strip().casefold()
        self._sync()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key is None:
            return
        key = str(getattr(event.row_key, "value", event.row_key))
        if key.startswith("plan:"):
            name = key[5:]
            plan = next((p for p in self._plans if str(p.get("name") or "") == name), None)
            if plan and plan.get("waves"):
                if name in self._expanded_plans:
                    self._expanded_plans.remove(name)
                    self._expanded_waves = {w for w in self._expanded_waves if w[0] != name}
                else:
                    self._expanded_plans.add(name)
                self._sync()
        elif key.startswith("wave:"):
            _, name, wave_id = key.split(":", 2)
            pair = (name, wave_id)
            if pair in self._expanded_waves:
                self._expanded_waves.remove(pair)
            else:
                self._expanded_waves.add(pair)
            self._sync()

    def _sync(self) -> None:
        selected = self.selected_key()
        desired: dict[str, list[Any]] = {}
        active_plans: set[str] = set()
        active_waves: set[tuple[str, str]] = set()
        for plan in self._plans:
            name = str(plan.get("name") or "")
            waves = plan.get("waves") or []
            tasks = plan.get("tasks")
            if tasks is None:
                total = int(plan.get("tasks_total") or 0)
                done = int(plan.get("tasks_completed") or 0)
                tasks = {}
            elif isinstance(tasks, dict):
                total = len(tasks)
                done = sum(status in ("completed", "merged") for status in tasks.values())
            else:
                total = len(tasks)
                done = sum(t.get("status") in ("completed", "merged") for t in tasks)
            bar = "━" * min(10, round(done / total * 10)) + "─" * (10 - min(10, round(done / total * 10))) if total else "──────────"
            delivery = {"in_main": "in main", "not_in_main": "not in main"}.get(plan.get("delivery"), _dash())
            age = _relative_age(plan.get("updated_at") or plan.get("last_updated"))
            label = ("- " if name in self._expanded_plans else "+ ") + name if waves else name
            cells = [label, f"{bar} {done}/{total}", delivery, plan.get("queue") or _dash(), age]
            visible = " ".join(c.plain if isinstance(c, Text) else str(c) for c in cells)
            active_plans.add(name)
            active_waves.update((name, str(wave.get("id", ""))) for wave in waves)
            if self._filter and self._filter not in visible.casefold():
                continue
            desired[f"plan:{name}"] = cells
            if name not in self._expanded_plans:
                continue
            for wave in waves:
                wave_id = str(wave.get("id", ""))
                pair = (name, wave_id)
                wave_tasks = wave.get("tasks") or []
                def status_for(task_id: str) -> Any:
                    if isinstance(tasks, dict):
                        return tasks.get(task_id)
                    return next((t.get("status") for t in tasks if t.get("id") == task_id), None)
                wave_done = sum(status_for(tid) in ("completed", "merged") for tid in wave_tasks)
                wave_key = f"wave:{name}:{wave_id}"
                desired[wave_key] = [f"  {'-' if pair in self._expanded_waves else '+'} Wave {wave_id}", f"{wave_done}/{len(wave_tasks)}", _dash(), _dash(), _dash()]
                if pair in self._expanded_waves:
                    for task_id in wave_tasks:
                        status = status_for(task_id) or "unknown"
                        desired[f"task:{name}:{wave_id}:{task_id}"] = [f"    {_GLYPHS.get(status, '?')} {task_id} ({status})", _dash(), _dash(), _dash(), _dash()]
        self._expanded_plans.intersection_update(active_plans)
        self._expanded_waves.intersection_update(active_waves)
        for key in list(self._keys):
            if key not in desired:
                self.remove_row(self._keys.pop(key))
        for key, cells in desired.items():
            if key not in self._keys:
                self._keys[key] = self.add_row(*cells, key=key)
                continue
            row_key = self._keys[key]
            old, row = self.get_row(row_key), self.get_row_index(row_key)
            for column, value in enumerate(cells):
                if old[column] != value:
                    self.update_cell_at(Coordinate(row, column), value)
        desired_order = list(desired)
        current_order = [str(getattr(key, "value", key)) for key in self.rows]
        if current_order != desired_order:
            scroll_x, scroll_y = self.scroll_offset
            self.clear()
            self._keys.clear()
            for key, cells in desired.items():
                self._keys[key] = self.add_row(*cells, key=key)
            self.scroll_to(scroll_x, scroll_y, animate=False, immediate=True)
        if selected is not None and selected in self._keys:
            self.move_cursor(row=self.get_row_index(self._keys[selected]), animate=False)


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
