"""Network-free reference implementation of the tracker contract."""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import quote

from snodo.trackers.base import TaskStatus, Tracker, TrackerError, TrackerItem, TrackerReference


class InMemoryTracker(Tracker):
    """Idempotent tracker useful in tests and examples; records every operation."""

    def __init__(self, project_root: str, config: Mapping[str, Any]) -> None:
        super().__init__(project_root, config)
        self.items: dict[TrackerReference, TrackerItem] = {}
        self.calls: list[tuple[Any, ...]] = []

    def ensure_item(self, reference: TrackerReference, title: str, parent: TrackerReference | None, status: TaskStatus) -> TrackerItem:
        self.calls.append(("ensure_item", reference, title, parent, status))
        if parent is not None and parent not in self.items:
            raise TrackerError(f"Parent tracker item does not exist: {parent}")
        if reference not in self.items:
            key = f"{reference.kind}-{quote(reference.id, safe='')}"
            self.items[reference] = TrackerItem(key, f"memory://items/{key}")
        return self.items[reference]

    def set_status(self, item: TrackerItem, status: TaskStatus) -> None:
        self.calls.append(("set_status", item, status))
        if item not in self.items.values():
            raise TrackerError(f"Unknown tracker item: {item.key}")

    def find_item(self, reference: TrackerReference) -> TrackerItem | None:
        self.calls.append(("find_item", reference))
        return self.items.get(reference)
