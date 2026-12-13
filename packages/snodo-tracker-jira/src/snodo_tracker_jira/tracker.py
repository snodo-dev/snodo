"""Jira implementation of Snodo's issue-tracker contract."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from snodo.trackers import TaskStatus, Tracker, TrackerError, TrackerItem, TrackerReference

from .client import JiraClient
from .settings import JiraSettings, parse_settings

_SNODO_LABEL = "snodo"
_LABEL_PREFIX = "snodo-ref-"
_GITHUB_URL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:issues|pull)/(?:[1-9][0-9]*)(?:#[A-Za-z0-9_-]+)?\Z")


class JiraTracker(Tracker):
    """Mirror plan, wave, and task references into a Jira project."""

    def __init__(self, project_root: str | Path, config: Mapping[str, Any]) -> None:
        super().__init__(project_root, config)
        self.settings: JiraSettings = parse_settings(config)
        self._client: JiraClient | None = None
        self._linked: set[tuple[str, str]] = set()
        self._created_by_reference: dict[tuple[str, str], str] = {}

    def _jira(self) -> JiraClient:
        if self._client is None:
            # Resolve secret references only when an operation actually needs Jira.
            email, token = self.settings.resolve_credentials()
            credentials: Any = {"email": email, "api_token": token} if self.settings.flavor == "cloud" else token
            self._client = JiraClient(self.settings.site, self.settings.flavor, credentials)
        return self._client

    @staticmethod
    def _reference_label(reference: TrackerReference) -> str:
        # Never place user-controlled reference text into JQL. Jira labels are
        # capped at 255 characters; this fixed-length digest is well below it.
        raw = f"{reference.kind}:{reference.id}".encode("utf-8")
        return _LABEL_PREFIX + hashlib.sha256(raw).hexdigest()

    def _summary(self, reference: TrackerReference, title: str) -> str:
        template = self.settings.title_formats.get(reference.kind, "{title}")
        return template.format(title=title, reference=reference.id)[:255]

    def find_item(self, reference: TrackerReference) -> TrackerItem | None:
        remembered_key = self._created_by_reference.get((reference.kind, reference.id))
        if remembered_key is not None:
            details = self._jira().read_issue(remembered_key)
            return TrackerItem(details["key"], details.get("url", ""))
        label = self._reference_label(reference)
        for issue in self._jira().find_issues_by_label(self.settings.project_key, label):
            # Jira search requires both the Snodo marker and reference digest.
            if not issue.get("key"):
                continue
            details = self._jira().read_issue(issue["key"])
            return TrackerItem(details["key"], details.get("url", ""))
        return None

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
        parent_key = None
        if parent is not None:
            parent_item = self.find_item(parent)
            if parent_item is None:
                raise TrackerError("Jira parent item does not exist")
            parent_key = parent_item.key
        labels = list(dict.fromkeys([_SNODO_LABEL, self._reference_label(reference), *self.settings.labels]))
        key = self._jira().create_issue(
            self.settings.project_key,
            self.settings.issue_types[reference.kind],
            self._summary(reference, title),
            parent_key,
            labels,
            self.settings.fields,
        )
        self._created_by_reference[(reference.kind, reference.id)] = key
        item = self._jira().read_issue(key)
        result = TrackerItem(item["key"], item.get("url", ""))
        self.set_status(result, status)
        self._add_remote_link(reference, result)
        return result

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
        client = self._jira()
        summary = self._summary(reference, title)
        current = client.read_issue_content(item.key)
        summary_changed = current["summary"] != summary
        description_changed = description is not None and current["description"] != client.description_payload(description)
        if not summary_changed and not description_changed:
            return False
        if not dry_run:
            fields: dict[str, str] = {}
            if summary_changed:
                fields["summary"] = summary
            if description_changed and description is not None:
                fields["description"] = description
            client.update_issue(item.key, **fields)
        return True

    def set_status(self, item: TrackerItem, status: TaskStatus) -> None:
        target = self.settings.status_mapping.get(status)
        if not target:
            return
        try:
            self._jira().move_issue(item.key, target)
        except Exception:
            # Workflow transitions are deliberately best effort.
            return

    def _add_remote_link(self, reference: TrackerReference, item: TrackerItem) -> None:
        if reference.kind not in ("wave", "task"):
            return
        url = reference.id
        if not _GITHUB_URL.fullmatch(url):
            return
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname != "github.com" or parts.username or parts.password:
            return
        marker = (item.key, url)
        if marker in self._linked:
            return
        self._jira().add_remote_link(item.key, url, "GitHub issue or pull request")
        self._linked.add(marker)

    def close(self) -> None:
        """Close the lazily-created HTTP client, if any."""
        if self._client is not None:
            self._client.close()
            self._client = None
