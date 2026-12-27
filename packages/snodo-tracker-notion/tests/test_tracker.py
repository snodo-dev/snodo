from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

import pytest

from snodo.trackers import TrackerError, TrackerItem, TrackerReference
from snodo_tracker_notion.blocks import blocks_match, to_blocks
from snodo_tracker_notion.client import NotionError
from snodo_tracker_notion.tracker import NotionTracker

DATA_SOURCE = "0123456789abcdef0123456789abcdef"
DASHED_DATA_SOURCE = "01234567-89ab-cdef-0123-456789abcdef"


def _text(value: Any) -> str | None:
    if not isinstance(value, Mapping):
        return None
    items = value.get("title", value.get("rich_text"))
    if not isinstance(items, list):
        return None
    parts = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        if isinstance(item.get("plain_text"), str):
            parts.append(item["plain_text"])
        elif isinstance(item.get("text"), Mapping):
            parts.append(str(item["text"].get("content", "")))
    return "".join(parts)


class FakeClient:
    def __init__(self, *_args, **_kwargs):
        self.pages: dict[str, dict[str, Any]] = {}
        self.page_blocks: dict[str, list[dict[str, Any]]] = {}
        self.created: list[tuple[str, dict[str, Any], Any]] = []
        self.updates: list[tuple[str, dict[str, Any]]] = []
        self.queries: list[tuple[str, Any]] = []
        self.appended: list[tuple[str, list[dict[str, Any]]]] = []
        self.deleted: list[str] = []
        self.foreign_pages: list[dict[str, Any]] = []
        self.refused = False
        self.closed = False
        self._next_block = 0

    def create_page(self, data_source_id, properties, children=None):
        self.created.append((data_source_id, deepcopy(properties), children))
        page_id = f"page-{len(self.pages) + 1}"
        page = {
            "id": page_id,
            "url": f"https://notion.so/{page_id}",
            "properties": deepcopy(properties),
        }
        self.pages[page_id] = page
        self.page_blocks[page_id] = []
        return deepcopy(page)

    def update_page(self, page_id, properties):
        if self.refused:
            raise NotionError("Notion update page failed (HTTP 500)")
        self.updates.append((page_id, deepcopy(properties)))
        page = self.pages[page_id]
        page["properties"].update(deepcopy(properties))
        return deepcopy(page)

    def read_page(self, page_id):
        return deepcopy(self.pages[page_id])

    def query_pages(self, data_source_id, filter=None):
        self.queries.append((data_source_id, deepcopy(filter)))
        results = []
        for page in self.pages.values():
            if filter is not None:
                property_name = filter["property"]
                expected = filter["rich_text"]["equals"]
                if _text(page["properties"].get(property_name)) != expected:
                    continue
            results.append(page)
        results.extend(self.foreign_pages)
        return deepcopy(results)

    def list_blocks(self, page_id):
        return deepcopy(self.page_blocks[page_id])

    def append_blocks(self, page_id, blocks):
        self.appended.append((page_id, deepcopy(blocks)))
        stored = []
        for block in blocks:
            self._next_block += 1
            item = deepcopy(block)
            item["id"] = f"block-{self._next_block}"
            stored.append(item)
        self.page_blocks[page_id].extend(stored)
        return [{"results": stored}]

    def delete_block(self, block_id):
        self.deleted.append(block_id)
        for blocks in self.page_blocks.values():
            for index, block in enumerate(blocks):
                if block.get("id") == block_id:
                    del blocks[index]
                    return {"id": block_id, "archived": True}
        return {}

    def close(self):
        self.closed = True


def make_tracker(monkeypatch, **extra):
    monkeypatch.setenv("NOTION_TOKEN", "test-token")
    client = FakeClient()
    monkeypatch.setattr("snodo_tracker_notion.tracker.NotionClient", lambda *args, **kwargs: client)
    config = {
        "data_source_id": DATA_SOURCE,
        "tracker": "notion",
        "tracker_identity": "tests",
        "title_formats": {
            "plan": "Plan: {title}",
            "wave": "Wave: {title}",
            "task": "{reference} — {title}",
        },
        "status_mapping": {
            "pending": "Not started",
            "in_progress": "In progress",
            "completed": "Done",
        },
    }
    config.update(extra)
    return NotionTracker(".", config), client


def test_operations_and_lazy_client_credentials(monkeypatch):
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    tracker = NotionTracker(".", {"data_source_id": DATA_SOURCE, "tracker": "notion"})
    assert tracker.operations == frozenset({"sync"})
    assert tracker._client is None
    with pytest.raises(TrackerError, match="NOTION_TOKEN"):
        tracker.find_item(TrackerReference("plan", "demo"))

    monkeypatch.setenv("NOTION_TOKEN", "test-token")
    client = FakeClient()
    calls = []

    def factory(*args, **kwargs):
        calls.append((args, kwargs))
        return client

    monkeypatch.setattr("snodo_tracker_notion.tracker.NotionClient", factory)
    assert tracker.find_item(TrackerReference("plan", "demo")) is None
    assert calls == [(("test-token", "2026-03-11"), {})]
    tracker.close()
    assert client.closed is True
    assert tracker._client is None
    tracker.close()


def test_find_item_hit_and_miss(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    label = tracker._reference_label(ref)
    assert label.startswith("snodo-ref-") and len(label) == len("snodo-ref-") + 64

    assert tracker.find_item(ref) is None
    assert client.queries[-1] == (
        DASHED_DATA_SOURCE,
        {"property": "Snodo ref", "rich_text": {"equals": label}},
    )

    page = client.create_page(
        DASHED_DATA_SOURCE,
        {
            "Name": {"title": [{"type": "text", "text": {"content": "Plan: Demo"}}]},
            "Snodo ref": {"rich_text": [{"type": "text", "text": {"content": label}}]},
        },
    )
    found = tracker.find_item(ref)
    assert found == TrackerItem(page["id"], page["url"])
    query_count = len(client.queries)
    assert tracker.find_item(ref) == found
    assert len(client.queries) == query_count

    other = TrackerReference("plan", "other")
    client.foreign_pages.append({
        "id": "foreign",
        "url": "https://notion.so/foreign",
        "properties": {
            "Snodo ref": {
                "rich_text": [{"plain_text": tracker._reference_label(TrackerReference("plan", "wrong"))}]
            }
        },
    })
    assert tracker.find_item(other) is None


def test_ensure_creates_expected_properties_and_is_idempotent(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    item = tracker.ensure_item(ref, "Demo", None, "pending")
    assert item == TrackerItem("page-1", "https://notion.so/page-1")
    assert len(client.created) == 1
    data_source_id, properties, children = client.created[0]
    assert data_source_id == DASHED_DATA_SOURCE
    assert children is None
    assert properties == {
        "Name": {"title": [{"type": "text", "text": {"content": "Plan: Demo"}}]},
        "Type": {"select": {"name": "Plan"}},
        "Snodo ref": {
            "rich_text": [
                {"type": "text", "text": {"content": tracker._reference_label(ref)}}
            ]
        },
    }
    assert client.updates == [
        ("page-1", {"Status": {"status": {"name": "Not started"}}})
    ]

    queries = len(client.queries)
    second = tracker.ensure_item(ref, "Changed", None, "completed")
    assert second == item
    assert len(client.created) == 1
    assert len(client.queries) == queries
    assert len(client.updates) == 1


def test_ensure_parent_relation_type_names_and_title_formats(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    plan = tracker.ensure_item(TrackerReference("plan", "demo"), "Demo", None, "pending")
    wave = tracker.ensure_item(
        TrackerReference("wave", "demo:1"),
        "Wave 1",
        TrackerReference("plan", "demo"),
        "pending",
    )
    task = tracker.ensure_item(
        TrackerReference("task", "demo:one"),
        "Do work",
        TrackerReference("wave", "demo:1"),
        "pending",
    )
    wave_properties = client.created[1][1]
    assert wave_properties["Name"]["title"][0]["text"]["content"] == "Wave: Wave 1"
    assert wave_properties["Type"] == {"select": {"name": "Wave"}}
    assert wave_properties["Parent"] == {"relation": [{"id": plan.key}]}
    task_properties = client.created[2][1]
    assert task_properties["Name"]["title"][0]["text"]["content"] == "demo:one — Do work"
    assert task_properties["Type"] == {"select": {"name": "Task"}}
    assert task_properties["Parent"] == {"relation": [{"id": wave.key}]}
    assert task.key == "page-3"


def test_ensure_missing_parent_raises_without_creating(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    with pytest.raises(TrackerError, match="parent"):
        tracker.ensure_item(
            TrackerReference("wave", "demo:1"),
            "Wave 1",
            TrackerReference("plan", "missing"),
            "pending",
        )
    assert client.created == []


def test_status_mapping_unmapped_and_errors_swallowed(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    item = tracker.ensure_item(TrackerReference("plan", "demo"), "Demo", None, "pending")
    client.updates.clear()

    tracker.set_status(item, "completed")
    assert client.updates == [
        (item.key, {"Status": {"status": {"name": "Done"}}})
    ]
    client.updates.clear()

    tracker.set_status(item, "errored")
    assert client.updates == []

    client.refused = True
    tracker.set_status(item, "completed")
    assert client.updates == []


def test_status_select_property_type(monkeypatch):
    tracker, client = make_tracker(monkeypatch, status_property_type="select")
    item = tracker.ensure_item(TrackerReference("plan", "demo"), "Demo", None, "pending")
    client.updates.clear()
    tracker.set_status(item, "completed")
    assert client.updates == [
        (item.key, {"Status": {"select": {"name": "Done"}}})
    ]


def test_update_item_idempotent_body_replacement_and_dry_run(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("task", "demo:one")
    item = tracker.ensure_item(ref, "Work", None, "pending")
    client.updates.clear()

    assert tracker.update_item(item, ref, "Work", "Existing") is True
    assert client.updates == []
    assert client.appended == [(item.key, to_blocks("Existing"))]
    assert client.deleted == []

    assert tracker.update_item(item, ref, "Work", "Existing") is False
    assert len(client.appended) == 1
    assert client.deleted == []

    assert tracker.update_item(item, ref, "Revised", "Existing") is True
    assert client.updates == [
        (item.key, {"Name": {"title": [{"type": "text", "text": {"content": "demo:one — Revised"}}]}})
    ]
    assert len(client.appended) == 1
    assert client.deleted == []

    assert tracker.update_item(item, ref, "Changed", "Other", dry_run=True) is True
    assert client.updates[-1][1]["Name"]["title"][0]["text"]["content"] == "demo:one — Revised"
    assert len(client.appended) == 1
    assert client.deleted == []

    assert tracker.update_item(item, ref, "Revised", "Other") is True
    assert len(client.deleted) == 1
    assert len(client.appended) == 2
    assert blocks_match(client.list_blocks(item.key), to_blocks("Other"))
    assert tracker.update_item(item, ref, "Revised", "Other") is False

    assert tracker.update_item(item, ref, "Final", None) is True
    assert len(client.deleted) == 1
    assert len(client.appended) == 2
    assert blocks_match(client.list_blocks(item.key), to_blocks("Other"))
    assert tracker.update_item(item, ref, "Final", None) is False

    assert tracker.update_item(item, ref, "Dry", None, dry_run=True) is True
    assert not tracker.update_item(item, ref, "Final", "Other", dry_run=True)

    assert tracker.update_item(item, ref, "Final", "") is True
    assert client.list_blocks(item.key) == []
    assert client.appended[-1] == (item.key, [])
    assert tracker.update_item(item, ref, "Final", "") is False


def test_github_url_column_only_for_qualifying_wave_or_task(monkeypatch):
    tracker, client = make_tracker(monkeypatch)

    def github_updates():
        return [entry for entry in client.updates if "GitHub" in entry[1]]

    issue_url = "https://github.com/acme/project/issues/12"
    ref = TrackerReference("wave", issue_url)
    tracker.ensure_item(ref, "Wave", None, "pending")
    tracker.ensure_item(ref, "Wave", None, "pending")
    assert github_updates() == [( "page-1", {"GitHub": {"url": issue_url}})]

    pull_url = "https://github.com/acme/project/pull/7"
    tracker.ensure_item(TrackerReference("task", pull_url), "Task", None, "pending")
    assert len(github_updates()) == 2
    assert github_updates()[-1][1] == {"GitHub": {"url": pull_url}}

    tracker.ensure_item(TrackerReference("task", "demo:one"), "Task", None, "pending")
    tracker.ensure_item(TrackerReference("plan", issue_url), "Plan", None, "pending")
    tracker.ensure_item(
        TrackerReference("task", "https://github.com.evil.test/acme/project/issues/1"),
        "Task",
        None,
        "pending",
    )
    tracker.ensure_item(
        TrackerReference("task", "http://github.com/acme/project/issues/2"),
        "Task",
        None,
        "pending",
    )
    assert len(github_updates()) == 2


def test_title_limit_shared_by_create_and_update(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    title = "x" * 300
    item = tracker.ensure_item(ref, title, None, "pending")
    created_title = client.created[0][1]["Name"]["title"][0]["text"]["content"]
    assert created_title == ("Plan: " + title)[:255]
    assert not tracker.update_item(item, ref, title, None)

    changed = "y" * 300
    assert tracker.update_item(item, ref, changed, None) is True
    assert client.updates[-1] == (
        item.key,
        {"Name": {"title": [{"type": "text", "text": {"content": ("Plan: " + changed)[:255]}}]}},
    )


def test_custom_property_names(monkeypatch):
    tracker, client = make_tracker(
        monkeypatch,
        properties={"title": "Title", "status": "State", "reference": "Ref"},
    )
    ref = TrackerReference("plan", "demo")
    item = tracker.ensure_item(ref, "Demo", None, "completed")
    properties = client.created[0][1]
    assert "Title" in properties and "Ref" in properties
    assert ("page-1", {"State": {"status": {"name": "Done"}}}) in client.updates
    assert tracker.update_item(item, ref, "Demo", "Body") is True
    assert len(client.appended) == 1


def test_update_error_is_not_swallowed(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    item = tracker.ensure_item(ref, "Demo", None, "pending")

    def fail(*_args, **_kwargs):
        raise NotionError("Notion read page failed (HTTP 500)")

    monkeypatch.setattr(client, "read_page", fail)
    with pytest.raises(TrackerError, match="read page failed"):
        tracker.update_item(item, ref, "Demo", "Body")
