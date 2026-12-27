"""Contract for intent-source integrations that read open items."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


class IntentSourceError(Exception):
    """Raised when an intent source operation cannot be completed."""


@dataclass(frozen=True)
class SourceItem:
    """An open item read from an external service."""

    external_id: str
    title: str
    body: str
    url: str
    updated_at: str
    author: str | None = None
    author_role: str | None = None


class IntentSource(ABC):
    """Base class for plugins registered in the ``snodo.intent_sources`` group."""

    operations: frozenset[str] = frozenset({"pull"})

    def __init__(self, project_root: str | Path, config: Mapping[str, Any]) -> None:
        self.project_root = Path(project_root)
        self.config = config

    @abstractmethod
    def list_items(self, limit: int) -> list[SourceItem]:
        """Return open items newest updated first, at most ``limit``."""
