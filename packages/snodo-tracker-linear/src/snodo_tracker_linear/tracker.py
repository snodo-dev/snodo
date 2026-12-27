"""Linear implementation of Snodo's issue-tracker contract."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from snodo.trackers import (
    TaskStatus,
    Tracker,
    TrackerError,
    TrackerItem,
    TrackerReference,
)

from .client import LinearClient
from .settings import LinearSettings, parse_settings

_REFERENCE_PREFIX = "snodo-ref-"
_GITHUB_URL = re.compile(
    r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:issues|pull)/(?:[1-9][0-9]*)(?:#[A-Za-z0-9_-]+)?\Z"
)


class LinearTracker(Tracker):
    """Mirror plan, wave, and task references into one Linear team."""

    def __init__(self, project_root: str | Path, config: Mapping[str, Any]) -> None:
        super().__init__(project_root, config)
        self.settings: LinearSettings = parse_settings(config)
        self._client: LinearClient | None = None
        self._team_info: dict[str, Any] | None = None
        self._linked: set[tuple[str, str]] = set()
        self._created_by_reference: dict[tuple[str, str], TrackerItem] = {}

    def _linear(self) -> LinearClient:
        if self._client is None:
            # Resolve secret references only when an operation actually needs Linear.
            token = self.settings.resolve_credentials()
            self._client = LinearClient(token, self.settings.auth)
        return self._client

    def _team(self) -> dict[str, Any]:
        if self._team_info is None:
            self._team_info = self._linear().find_team(self.settings.team_key)
        return self._team_info

    @staticmethod
    def _reference_label(reference: TrackerReference) -> str:
        raw = f"{reference.kind}:{reference.id}".encode("utf-8")
        return _REFERENCE_PREFIX + hashlib.sha256(raw).hexdigest()

    def _title(self, reference: TrackerReference, title: str) -> str:
        template = self.settings.title_formats.get(reference.kind, "{title}")
        return template.format(title=title, reference=reference.id)[:255]

    def _state_id(self, status: TaskStatus) -> str | None:
        target = self.settings.status_mapping.get(status)
        if not target:
            return None
        wanted = target.casefold()
        for state in self._team().get("states") or []:
            if not isinstance(state, Mapping):
                continue
            name = state.get("name")
            state_id = state.get("id")
            if isinstance(name, str) and name.casefold() == wanted and state_id:
                return str(state_id)
        return None

    def find_item(self, reference: TrackerReference) -> TrackerItem | None:
        memo_key = (reference.kind, reference.id)
        remembered = self._created_by_reference.get(memo_key)
        if remembered is not None:
            return remembered
        label = self._reference_label(reference)
        issue = self._linear().find_issue_by_label(label)
        if issue is None:
            return None
        item = TrackerItem(str(issue.get("id", "")), str(issue.get("url", "")))
        self._created_by_reference[memo_key] = item
        return item

    def ensure_item(
        self,
        reference: TrackerReference,
        title: str,
        parent: TrackerReference | None,
        status: TaskStatus,
    ) -> TrackerItem:
        existing = self.find_item(reference)
        if existing is not None:
            return existing
        parent_id = None
        if parent is not None:
            parent_item = self.find_item(parent)
            if parent_item is None:
                raise TrackerError("Linear parent item does not exist")
            parent_id = parent_item.key
        team = self._team()
        team_id = str(team["id"])
        label = self._reference_label(reference)
        label_id = self._linear().ensure_label(team_id, label)
        state_id = self._state_id(status)
        issue = self._linear().create_issue(
            team_id,
            self._title(reference, title),
            "",
            parent_id=parent_id,
            label_ids=[label_id],
            state_id=state_id,
        )
        item = TrackerItem(str(issue.get("id", "")), str(issue.get("url", "")))
        self._created_by_reference[(reference.kind, reference.id)] = item
        self._add_github_link(reference, item)
        return item

    def update_item(
        self,
        item: TrackerItem,
        reference: TrackerReference,
        title: str,
        description: str | None,
        *,
        dry_run: bool = False,
    ) -> bool:
        """Update changed content, preserving an unspecified description."""
        client = self._linear()
        expected_title = self._title(reference, title)
        current = client.read_issue(item.key)
        title_changed = current.get("title") != expected_title
        description_changed = (
            description is not None and current.get("description") != description
        )
        if not title_changed and not description_changed:
            return False
        if dry_run:
            return True
        fields: dict[str, str] = {}
        if title_changed:
            fields["title"] = expected_title
        if description_changed and description is not None:
            fields["description"] = description
        client.update_issue(item.key, **fields)
        return True

    def set_status(self, item: TrackerItem, status: TaskStatus) -> None:
        if not self.settings.status_mapping.get(status):
            return
        try:
            state_id = self._state_id(status)
            if state_id is None:
                return
            self._linear().update_issue(item.key, state_id=state_id)
        except Exception:
            # Workflow state changes are deliberately best effort.
            return

    def _add_github_link(self, reference: TrackerReference, item: TrackerItem) -> None:
        if reference.kind not in ("wave", "task"):
            return
        url = reference.id
        if not _GITHUB_URL.fullmatch(url):
            return
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.hostname != "github.com"
            or parts.username
            or parts.password
        ):
            return
        marker = (item.key, url)
        if marker in self._linked:
            return
        self._linear().add_attachment(item.key, url, "GitHub issue or pull request")
        self._linked.add(marker)

    def close(self) -> None:
        """Close the lazily-created HTTP client, if any."""
        if self._client is not None:
            self._client.close()
            self._client = None
