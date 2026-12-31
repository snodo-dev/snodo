"""Compact table of running and recently finished recon and review work."""

from __future__ import annotations

from typing import Any

from textual.coordinate import Coordinate
from textual.widgets import DataTable


class ReconsTable(DataTable):
    """Snapshot-driven recon rows with stable selection and text filtering."""

    def __init__(self, **kwargs: Any):
        kwargs.setdefault("cursor_type", "row")
        super().__init__(**kwargs)
        self._row_keys: dict[str, Any] = {}
        self._recons: list[dict[str, Any]] = []
        self._filter = ""
        self.add_columns("Recon", "Status", "Agents", "Age", "Query")
        self.display = False

    @property
    def selected_recon_id(self) -> str | None:
        """Return the selected recon id, if the cursor is on a recon row."""
        if not self.row_count or self.cursor_row is None:
            return None
        key = self._row_locations.get_key(self.cursor_row)
        return str(getattr(key, "value", key))

    @property
    def selected_recon(self) -> dict[str, Any] | None:
        """Return the selected row data, including review rows."""
        selected = self.selected_recon_id
        if selected is None:
            return None
        for recon in self._recons:
            if str(recon.get("id") or "") == selected:
                return recon
        return None

    def update(self, recons: list[dict[str, Any]]) -> None:  # type: ignore[override]
        self._recons = list(recons)
        self._sync()

    def filter(self, text: str) -> None:
        self._filter = text.strip().casefold()
        self._sync()

    def _sync(self) -> None:
        selected = self.selected_recon_id
        rows = sorted(
            self._recons,
            key=lambda recon: (
                str(recon.get("status") or "").casefold() != "running",
                _age_sort(recon.get("age_seconds", recon.get("age"))),
            ),
        )
        desired: dict[str, list[str]] = {}
        for recon in rows:
            key = str(recon.get("id") or "")
            total = recon.get("agent_count", 0)
            done = recon.get("agents_done", 0)
            age = recon.get("age_seconds")
            if age is None:
                age = recon.get("age")
            query = recon.get("query")
            if query is None:
                query = recon.get("summary")
            cells = [
                key or "—",
                str(recon.get("status") or ""),
                f"{done} of {total}",
                _format_age(age),
                " ".join(str(query or "").split()),
            ]
            if self._filter and self._filter not in " ".join(cells).casefold():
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
            row_index = self.get_row_index(row_key)
            for column, value in enumerate(cells):
                if existing[column] != value:
                    self.update_cell_at(Coordinate(row_index, column), value)
        self.display = bool(desired)
        if selected is not None and selected in self._row_keys:
            self.move_cursor(row=self.get_row_index(self._row_keys[selected]), animate=False)


def _age_sort(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("inf")


def _format_age(value: Any) -> str:
    if value is None:
        return "—"
    try:
        seconds = max(0, int(float(value)))
    except (TypeError, ValueError):
        return str(value)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"
