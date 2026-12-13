"""Network-free reference implementation of the tracker contract."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

from snodo.trackers.base import TaskStatus, Tracker, TrackerError, TrackerItem, TrackerReference


def _item_key(reference: TrackerReference) -> str:
    return f"{reference.kind}-{quote(reference.id, safe='')}"


class InMemoryTracker(Tracker):
    """Idempotent tracker useful in tests and examples; records every operation."""

    def __init__(self, project_root: str | Path, config: Mapping[str, Any]) -> None:
        super().__init__(project_root, config)
        self.items: dict[TrackerReference, TrackerItem] = {}
        self.content: dict[TrackerReference, tuple[str, str | None]] = {}
        self.calls: list[tuple[Any, ...]] = []

    def ensure_item(self, reference: TrackerReference, title: str, parent: TrackerReference | None, status: TaskStatus) -> TrackerItem:
        self.calls.append(("ensure_item", reference, title, parent, status))
        if parent is not None and parent not in self.items:
            raise TrackerError(f"Parent tracker item does not exist: {parent}")
        if reference not in self.items:
            key = _item_key(reference)
            self.items[reference] = TrackerItem(key, f"memory://items/{key}")
            self.content[reference] = (title, None)
        return self.items[reference]

    def update_item(
        self,
        item: TrackerItem,
        reference: TrackerReference,
        title: str,
        description: str | None,
        *,
        dry_run: bool = False,
    ) -> bool:
        self.calls.append(("update_item", item, reference, title, description, dry_run))
        if item.key != _item_key(reference):
            raise TrackerError(f"Unknown tracker item for reference {reference}: {item.key}")
        if reference not in self.content:
            # A saved mapping can outlive the in-memory data it referred to.
            return False
        content = (title, description)
        changed = self.content[reference] != content
        if changed and not dry_run:
            self.content[reference] = content
        return changed

    def set_status(self, item: TrackerItem, status: TaskStatus) -> None:
        self.calls.append(("set_status", item, status))
        if item not in self.items.values():
            raise TrackerError(f"Unknown tracker item: {item.key}")

    def find_item(self, reference: TrackerReference) -> TrackerItem | None:
        self.calls.append(("find_item", reference))
        return self.items.get(reference)
