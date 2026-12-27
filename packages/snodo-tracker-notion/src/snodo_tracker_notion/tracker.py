"""Notion implementation of Snodo's issue-tracker contract."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from snodo.trackers import TaskStatus, Tracker, TrackerError, TrackerItem, TrackerReference

from .blocks import blocks_match, to_blocks
from .client import NotionClient
from .settings import NotionSettings, parse_settings

_REFERENCE_PREFIX = "snodo-ref-"
_GITHUB_URL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/(?:issues|pull)/(?:[1-9][0-9]*)(?:#[A-Za-z0-9_-]+)?\Z")


def _property_text(value: Any) -> str | None:
    """Read plain text from a Notion title or rich-text property."""
    if not isinstance(value, Mapping):
        return None
    items = value.get("title")
    if items is None:
        items = value.get("rich_text")
    if not isinstance(items, list):
        return None
    parts: list[str] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        plain = item.get("plain_text")
        if isinstance(plain, str):
            parts.append(plain)
            continue
        text = item.get("text")
        if isinstance(text, Mapping):
            content = text.get("content")
            if isinstance(content, str):
                parts.append(content)
    return "".join(parts)


class NotionTracker(Tracker):
    """Mirror plan, wave, and task references into a Notion data source."""

    def __init__(self, project_root: str | Path, config: Mapping[str, Any]) -> None:
        super().__init__(project_root, config)
        self.settings: NotionSettings = parse_settings(config)
        self._client: NotionClient | None = None
        self._linked: set[tuple[str, str]] = set()
        self._created_by_reference: dict[tuple[str, str], TrackerItem] = {}

    def _notion(self) -> NotionClient:
        if self._client is None:
            # Resolve secret references only when an operation actually needs Notion.
            token = self.settings.resolve_credentials()
            self._client = NotionClient(token, self.settings.notion_version)
        return self._client

    @staticmethod
    def _reference_label(reference: TrackerReference) -> str:
        raw = f"{reference.kind}:{reference.id}".encode("utf-8")
        return _REFERENCE_PREFIX + hashlib.sha256(raw).hexdigest()

    def _title(self, reference: TrackerReference, title: str) -> str:
        template = self.settings.title_formats.get(reference.kind, "{title}")
        return template.format(title=title, reference=reference.id)[:255]

    @staticmethod
    def _title_value(text: str) -> dict[str, Any]:
        return {"title": [{"type": "text", "text": {"content": text}}]}

    def _status_value(self, name: str) -> dict[str, Any]:
        if self.settings.status_property_type == "select":
            return {"select": {"name": name}}
        return {"status": {"name": name}}

    def find_item(self, reference: TrackerReference) -> TrackerItem | None:
        remembered = self._created_by_reference.get((reference.kind, reference.id))
        if remembered is not None:
            return remembered
        client = self._notion()
        label = self._reference_label(reference)
        reference_property = self.settings.properties["reference"]
        pages = client.query_pages(
            self.settings.data_source_id,
            {"property": reference_property, "rich_text": {"equals": label}},
        )
        for page in pages:
            page_id = page.get("id")
            if not isinstance(page_id, str) or not page_id:
                continue
            properties = page.get("properties")
            if isinstance(properties, Mapping):
                found = _property_text(properties.get(reference_property))
                if found is not None and found != label:
                    continue
            item = TrackerItem(page_id, str(page.get("url", "")))
            self._created_by_reference[(reference.kind, reference.id)] = item
            return item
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
        parent_id = None
        if parent is not None:
            parent_item = self.find_item(parent)
            if parent_item is None:
                raise TrackerError("Notion parent item does not exist")
            parent_id = parent_item.key
        properties: dict[str, Any] = {
            self.settings.properties["title"]: self._title_value(self._title(reference, title)),
            self.settings.properties["type"]: {
                "select": {"name": self.settings.type_names[reference.kind]}
            },
            self.settings.properties["reference"]: {
                "rich_text": [
                    {
                        "type": "text",
                        "text": {"content": self._reference_label(reference)},
                    }
                ]
            },
        }
        if parent_id is not None:
            properties[self.settings.properties["parent"]] = {
                "relation": [{"id": parent_id}]
            }
        page = self._notion().create_page(self.settings.data_source_id, properties)
        item = TrackerItem(str(page.get("id", "")), str(page.get("url", "")))
        self._created_by_reference[(reference.kind, reference.id)] = item
        self.set_status(item, status)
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
        client = self._notion()
        title_property = self.settings.properties["title"]
        expected_title = self._title(reference, title)
        page = client.read_page(item.key)
        properties = page.get("properties")
        current_title = _property_text(
            properties.get(title_property) if isinstance(properties, Mapping) else None
        )
        title_changed = current_title != expected_title
        existing_blocks: list[dict[str, Any]] | None = None
        expected_blocks: list[dict[str, Any]] | None = None
        body_changed = False
        if description is not None:
            expected_blocks = to_blocks(description)
            existing_blocks = client.list_blocks(item.key)
            body_changed = not blocks_match(existing_blocks, expected_blocks)
        if not title_changed and not body_changed:
            return False
        if dry_run:
            return True
        if title_changed:
            client.update_page(item.key, {title_property: self._title_value(expected_title)})
        if body_changed:
            assert existing_blocks is not None and expected_blocks is not None
            for block in existing_blocks:
                block_id = block.get("id") if isinstance(block, Mapping) else None
                if isinstance(block_id, str) and block_id:
                    client.delete_block(block_id)
            client.append_blocks(item.key, expected_blocks)
        return True

    def set_status(self, item: TrackerItem, status: TaskStatus) -> None:
        target = self.settings.status_mapping.get(status)
        if not target:
            return
        try:
            self._notion().update_page(
                item.key,
                {self.settings.properties["status"]: self._status_value(target)},
            )
        except Exception:
            # Status updates are deliberately best effort.
            return

    def _add_github_link(self, reference: TrackerReference, item: TrackerItem) -> None:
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
        self._notion().update_page(
            item.key, {self.settings.properties["github"]: {"url": url}}
        )
        self._linked.add(marker)

    def close(self) -> None:
        """Close the lazily-created HTTP client, if any."""
        if self._client is not None:
            self._client.close()
            self._client = None
