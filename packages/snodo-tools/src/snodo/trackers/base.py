"""Contract for issue-tracker integrations."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping


TrackerKind = Literal["plan", "wave", "task"]
TaskStatus = Literal["pending", "in_progress", "completed", "blocked", "errored", "unmerged"]


class TrackerError(Exception):
    """Raised when a tracker operation cannot be completed."""


@dataclass(frozen=True)
class TrackerReference:
    """Stable Snodo identity for an item mirrored to a tracker."""

    kind: TrackerKind
    id: str


@dataclass(frozen=True)
class TrackerItem:
    """Tracker's opaque item key and its browser URL."""

    key: str
    url: str


class Tracker(ABC):
    """Base class for plugins registered in the ``snodo.trackers`` group."""

    operations: frozenset[str] = frozenset({"sync"})

    def __init__(self, project_root: str | Path, config: Mapping[str, Any]) -> None:
        self.project_root = Path(project_root)
        self.config = config

    @abstractmethod
    def ensure_item(
        self,
        reference: TrackerReference,
        title: str,
        parent: TrackerReference | None,
        status: TaskStatus,
    ) -> TrackerItem:
        """Find or create the item for ``reference`` (idempotently)."""

    def update_item(
        self,
        item: TrackerItem,
        reference: TrackerReference,
        title: str,
        description: str | None,
        *,
        dry_run: bool = False,
    ) -> bool:
        """Apply title and plain-text description, returning whether either changed.

        ``None`` represents an absent description. In a dry run, report whether
        the content would change without writing it. Plugins may leave content
        updates unsupported by inheriting this no-op implementation.
        """
        return False

    @abstractmethod
    def set_status(self, item: TrackerItem, status: TaskStatus) -> None:
        """Apply a Snodo task status using the tracker's workflow mapping."""

    @abstractmethod
    def find_item(self, reference: TrackerReference) -> TrackerItem | None:
        """Find an existing item by stable Snodo reference, if one exists."""
