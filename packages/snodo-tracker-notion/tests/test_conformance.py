from __future__ import annotations

import json
import re
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest

from snodo.trackers import Tracker, TrackerReference
from snodo.trackers.conformance import run_tracker_contract
from snodo.trackers.reconciler import reconcile_plan
from snodo_tracker_notion.client import NotionClient
from snodo_tracker_notion.tracker import NotionTracker

DATA_SOURCE_ID = "01234567-89ab-cdef-0123-456789abcdef"
BEARER = "fake-notion-token"
_PAGE_PATH = re.compile(r"/v1/pages/([^/]+)")
_QUERY_PATH = re.compile(r"/v1/data_sources/([^/]+)/query")
_BLOCKS_PATH = re.compile(r"/v1/blocks/([^/]+)/children")
_BLOCK_PATH = re.compile(r"/v1/blocks/([^/]+)")


def _error(status: int, code: str, message: str) -> httpx.Response:
    return httpx.Response(
        status,
        json={"object": "error", "status": status, "code": code, "message": message},
    )


def _plain_text(property_value: Any) -> str | None:
    if not isinstance(property_value, Mapping):
        return None
    items = property_value.get("title")
    if items is None:
        items = property_value.get("rich_text")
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


class _FakeNotion:
    """In-memory Notion REST service for the routes NotionClient uses."""

    def __init__(self, data_source_id: str, token: str = BEARER) -> None:
        self.data_source_id = data_source_id
        self.token = token
        self.pages: dict[str, dict[str, Any]] = {}
        self.page_blocks: dict[str, list[dict[str, Any]]] = {}
        self.requests: list[httpx.Request] = []
        self.writes: list[tuple[str, str]] = []
        self.query_page_limit = 2
        self.block_page_limit = 2
        self.fail = False
        self._next_page = 1
        self._next_block = 1

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            return _error(500, "internal_server_error", "simulated failure")
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return _error(401, "unauthorized", "API token is invalid.")
        if not request.headers.get("Notion-Version"):
            return _error(400, "validation_error", "Notion-Version header is required.")
        path = request.url.path
        method = request.method
        if path == "/v1/pages" and method == "POST":
            return self._create_page(request)
        if match := _QUERY_PATH.fullmatch(path):
            if method != "POST":
                return _error(405, "method_not_allowed", "Expected POST.")
            return self._query_pages(request, unquote(match.group(1)))
        if match := _PAGE_PATH.fullmatch(path):
            page_id = unquote(match.group(1))
            if method == "GET":
                return self._read_page(page_id)
            if method == "PATCH":
                return self._update_page(request, page_id)
            return _error(405, "method_not_allowed", "Unsupported page method.")
        if match := _BLOCKS_PATH.fullmatch(path):
            block_id = unquote(match.group(1))
            if method == "GET":
                return self._list_blocks(request, block_id)
            if method == "PATCH":
                return self._append_blocks(request, block_id)
            return _error(405, "method_not_allowed", "Unsupported blocks method.")
        if match := _BLOCK_PATH.fullmatch(path):
            if method != "DELETE":
                return _error(405, "method_not_allowed", "Expected DELETE.")
            return self._delete_block(unquote(match.group(1)))
        return _error(404, "object_not_found", f"Unsupported route {method} {path}")

    @staticmethod
    def _body(request: httpx.Request) -> Mapping[str, Any] | None:
        try:
            payload = json.loads(request.content) if request.content else None
        except ValueError:
            return None
        return payload if isinstance(payload, Mapping) else None

    @staticmethod
    def _validate_properties(properties: Any) -> str | None:
        if not isinstance(properties, Mapping):
            return "properties must be an object"
        for name, value in properties.items():
            if not isinstance(name, str) or not name:
                return "property names must be non-empty strings"
            if not isinstance(value, Mapping) or not value:
                return f"property {name!r} must be a property value object"
            known = [key for key in ("title", "rich_text", "select", "status", "relation", "url") if key in value]
            if len(known) != 1:
                return f"property {name!r} must set exactly one supported property type"
            kind = known[0]
            payload = value[kind]
            if kind in ("title", "rich_text"):
                if not isinstance(payload, list):
                    return f"property {name!r} {kind} must be a list"
                for item in payload:
                    if not isinstance(item, Mapping) or not isinstance(item.get("text"), Mapping):
                        return f"property {name!r} {kind} items must carry text"
                    if not isinstance(item["text"].get("content"), str):
                        return f"property {name!r} {kind} text content must be a string"
            elif kind in ("select", "status"):
                if not isinstance(payload, Mapping) or not isinstance(payload.get("name"), str):
                    return f"property {name!r} {kind} must carry a name"
            elif kind == "relation":
                if not isinstance(payload, list):
                    return f"property {name!r} relation must be a list"
                for entry in payload:
                    if not isinstance(entry, Mapping) or not isinstance(entry.get("id"), str):
                        return f"property {name!r} relation entries must carry an id"
            elif not isinstance(payload, str):
                return f"property {name!r} url must be a string"
        return None

    def _create_page(self, request: httpx.Request) -> httpx.Response:
        body = self._body(request)
        if body is None:
            return _error(400, "validation_error", "Request body must be a JSON object.")
        parent = body.get("parent")
        if parent != {"type": "data_source_id", "data_source_id": self.data_source_id}:
            return _error(400, "validation_error", "parent must reference the configured data_source_id.")
        properties = body.get("properties")
        problem = self._validate_properties(properties)
        if problem is not None:
            return _error(400, "validation_error", problem)
        assert isinstance(properties, Mapping)
        if not any("title" in value for value in properties.values() if isinstance(value, Mapping)):
            return _error(400, "validation_error", "A title property is required.")
        children = body.get("children")
        if children is not None and (not isinstance(children, list) or not children):
            return _error(400, "validation_error", "children must be a non-empty list when present.")
        page_id = f"page-{self._next_page}"
        self._next_page += 1
        page = {
            "object": "page",
            "id": page_id,
            "parent": {"type": "data_source_id", "data_source_id": self.data_source_id},
            "archived": False,
            "properties": deepcopy(dict(properties)),
            "url": f"https://www.notion.so/{page_id.replace('-', '')}",
        }
        self.pages[page_id] = page
        self.page_blocks[page_id] = []
        if children is not None:
            problem = self._validate_children(children)
            if problem is not None:
                return _error(400, "validation_error", problem)
            self._store_blocks(page_id, children)
        self.writes.append(("POST /v1/pages", page_id))
        return httpx.Response(200, json=deepcopy(page))

    def _update_page(self, request: httpx.Request, page_id: str) -> httpx.Response:
        page = self.pages.get(page_id)
        if page is None:
            return _error(404, "object_not_found", f"Could not find page {page_id}.")
        body = self._body(request)
        if body is None or set(body) != {"properties"}:
            return _error(400, "validation_error", "Page update body must carry only properties.")
        properties = body["properties"]
        problem = self._validate_properties(properties)
        if problem is not None:
            return _error(400, "validation_error", problem)
        assert isinstance(properties, Mapping)
        page["properties"].update(deepcopy(dict(properties)))
        self.writes.append(("PATCH /v1/pages/{id}", page_id))
        return httpx.Response(200, json=deepcopy(page))

    def _read_page(self, page_id: str) -> httpx.Response:
        page = self.pages.get(page_id)
        if page is None:
            return _error(404, "object_not_found", f"Could not find page {page_id}.")
        return httpx.Response(200, json=deepcopy(page))

    def _query_pages(self, request: httpx.Request, data_source_id: str) -> httpx.Response:
        if data_source_id != self.data_source_id:
            return _error(404, "object_not_found", f"Could not find data source {data_source_id}.")
        body = self._body(request)
        if body is None:
            return _error(400, "validation_error", "Query body must be a JSON object.")
        page_size = body.get("page_size", 100)
        if not isinstance(page_size, int) or isinstance(page_size, bool) or not 1 <= page_size <= 100:
            return _error(400, "validation_error", "page_size must be between 1 and 100.")
        offset = self._cursor_offset(body.get("start_cursor"))
        if offset is None:
            return _error(400, "validation_error", "start_cursor is invalid.")
        results = list(self.pages.values())
        filter_obj = body.get("filter")
        if filter_obj is not None:
            if not isinstance(filter_obj, Mapping):
                return _error(400, "validation_error", "filter must be an object.")
            property_name = filter_obj.get("property")
            rich_text = filter_obj.get("rich_text")
            if (
                not isinstance(property_name, str)
                or not isinstance(rich_text, Mapping)
                or set(rich_text) != {"equals"}
                or not isinstance(rich_text.get("equals"), str)
            ):
                return _error(400, "validation_error", "Only rich_text equals filters are supported.")
            expected = rich_text["equals"]
            results = [
                page
                for page in results
                if _plain_text(page["properties"].get(property_name)) == expected
            ]
        limit = min(page_size, self.query_page_limit)
        selected = results[offset : offset + limit]
        next_offset = offset + len(selected)
        has_more = next_offset < len(results)
        response = {
            "object": "list",
            "results": deepcopy(selected),
            "has_more": has_more,
            "next_cursor": f"cursor-{next_offset}" if has_more else None,
            "type": "page_or_data_source",
        }
        return httpx.Response(200, json=response)

    def _list_blocks(self, request: httpx.Request, page_id: str) -> httpx.Response:
        blocks = self.page_blocks.get(page_id)
        if blocks is None:
            return _error(404, "object_not_found", f"Could not find block {page_id}.")
        raw_size = request.url.params.get("page_size", "100")
        try:
            page_size = int(raw_size)
        except ValueError:
            return _error(400, "validation_error", "page_size must be an integer.")
        if not 1 <= page_size <= 100:
            return _error(400, "validation_error", "page_size must be between 1 and 100.")
        offset = self._cursor_offset(request.url.params.get("start_cursor"))
        if offset is None:
            return _error(400, "validation_error", "start_cursor is invalid.")
        limit = min(page_size, self.block_page_limit)
        selected = blocks[offset : offset + limit]
        next_offset = offset + len(selected)
        has_more = next_offset < len(blocks)
        return httpx.Response(
            200,
            json={
                "object": "list",
                "results": deepcopy(selected),
                "has_more": has_more,
                "next_cursor": f"cursor-{next_offset}" if has_more else None,
                "type": "block",
            },
        )

    def _append_blocks(self, request: httpx.Request, page_id: str) -> httpx.Response:
        if page_id not in self.page_blocks:
            return _error(404, "object_not_found", f"Could not find block {page_id}.")
        body = self._body(request)
        if body is None or set(body) != {"children"} or not isinstance(body["children"], list):
            return _error(400, "validation_error", "Block append body must carry children.")
        children = body["children"]
        if not children:
            return _error(400, "validation_error", "children must not be empty.")
        if len(children) > 100:
            return _error(400, "validation_error", "children must contain at most 100 blocks.")
        problem = self._validate_children(children)
        if problem is not None:
            return _error(400, "validation_error", problem)
        stored = self._store_blocks(page_id, children)
        self.writes.append(("PATCH /v1/blocks/{id}/children", page_id))
        return httpx.Response(
            200,
            json={
                "object": "list",
                "results": deepcopy(stored),
                "has_more": False,
                "next_cursor": None,
                "type": "block",
            },
        )

    def _delete_block(self, block_id: str) -> httpx.Response:
        for blocks in self.page_blocks.values():
            for index, block in enumerate(blocks):
                if block.get("id") == block_id:
                    del blocks[index]
                    self.writes.append(("DELETE /v1/blocks/{id}", block_id))
                    return httpx.Response(
                        200,
                        json={"object": "block", "id": block_id, "archived": True},
                    )
        return _error(404, "object_not_found", f"Could not find block {block_id}.")

    @staticmethod
    def _validate_children(children: list[Any]) -> str | None:
        for block in children:
            if not isinstance(block, Mapping):
                return "each child must be a block object"
            if block.get("object") != "block":
                return "each child must have object 'block'"
            block_type = block.get("type")
            payload = block.get(block_type) if isinstance(block_type, str) else None
            if not isinstance(payload, Mapping) or not isinstance(payload.get("rich_text"), list):
                return f"block type {block_type!r} must carry rich_text"
            for item in payload["rich_text"]:
                if not isinstance(item, Mapping) or not isinstance(item.get("text"), Mapping):
                    return "rich_text items must carry text"
                if not isinstance(item["text"].get("content"), str):
                    return "rich_text text content must be a string"
        return None

    def _store_blocks(self, page_id: str, children: list[dict[str, Any]]) -> list[dict[str, Any]]:
        stored: list[dict[str, Any]] = []
        for block in children:
            block_id = f"block-{self._next_block}"
            self._next_block += 1
            copied = deepcopy(block)
            copied["object"] = "block"
            copied["id"] = block_id
            copied["archived"] = False
            block_type = copied.get("type")
            payload = copied.get(block_type) if isinstance(block_type, str) else None
            if isinstance(payload, Mapping) and isinstance(payload.get("rich_text"), list):
                for item in payload["rich_text"]:
                    if isinstance(item, Mapping) and "plain_text" not in item:
                        text = item.get("text")
                        item["plain_text"] = (
                            text.get("content", "") if isinstance(text, Mapping) else ""
                        )
            stored.append(copied)
            self.page_blocks[page_id].append(copied)
        return stored

    @staticmethod
    def _cursor_offset(cursor: Any) -> int | None:
        if cursor is None:
            return 0
        if not isinstance(cursor, str) or not cursor.startswith("cursor-"):
            return None
        suffix = cursor.removeprefix("cursor-")
        if not suffix.isdigit():
            return None
        return int(suffix)


def _config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "data_source_id": DATA_SOURCE_ID,
        "token": "env:NOTION_TOKEN",
        "tracker": "notion",
        "tracker_identity": "conformance",
        "status_mapping": {
            "pending": "Not started",
            "in_progress": "In progress",
            "completed": "Done",
            "blocked": "Blocked",
            "errored": "Errored",
            "unmerged": "Unmerged",
        },
    }
    config.update(overrides)
    return config


def _install(monkeypatch: pytest.MonkeyPatch, fake: _FakeNotion) -> None:
    monkeypatch.setenv("NOTION_TOKEN", BEARER)

    def client_factory(token: str, api_version: str) -> NotionClient:
        return NotionClient(token, api_version, transport=httpx.MockTransport(fake))

    monkeypatch.setattr("snodo_tracker_notion.tracker.NotionClient", client_factory)


class _MemoryMappingStore:
    def __init__(self) -> None:
        self.entries: dict[tuple[str, str, str, str, str], dict[str, str]] = {}

    def get_entry(
        self, tracker: str, identity: str, plan: str, kind: str, item_id: str
    ) -> dict[str, str] | None:
        return self.entries.get((tracker, identity, plan, kind, item_id))

    def put_entry(
        self,
        tracker: str,
        identity: str,
        plan: str,
        kind: str,
        item_id: str,
        key: str,
        url: str,
        status: str,
    ) -> dict[str, str]:
        entry = {"key": key, "url": url, "status": status}
        self.entries[(tracker, identity, plan, kind, item_id)] = entry
        return entry


def _small_plan() -> dict[str, Any]:
    return {
        "name": "notion-sync",
        "intent": "Mirror the plan into Notion",
        "waves": [
            {
                "id": "1",
                "title": "Foundation",
                "description": "Build the contract checks",
                "tasks": [
                    {
                        "id": "1.1",
                        "title": "Write the client",
                        "description": "Call the Notion API",
                        "status": "pending",
                    },
                    {
                        "id": "1.2",
                        "title": "Add the tracker",
                        "description": "Add tracker\n\n- plan\n- wave",
                        "status": "completed",
                    },
                ],
            }
        ],
    }


def test_notion_tracker_conforms(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeNotion(DATA_SOURCE_ID)
    _install(monkeypatch, fake)
    trackers: list[NotionTracker] = []

    def factory(root: Path, config: Mapping[str, Any]) -> Tracker:
        tracker = NotionTracker(root, {**_config(), **config})
        trackers.append(tracker)
        return tracker

    def failure_probe(tracker: Tracker) -> None:
        fake.fail = True
        try:
            tracker.find_item(TrackerReference("task", "contract-failure"))
        finally:
            fake.fail = False

    try:
        run_tracker_contract(factory, failure_probe=failure_probe)
    finally:
        for tracker in trackers:
            tracker.close()
    assert len(fake.pages) == 3


def test_reconciler_creates_pages_once_and_then_reports_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeNotion(DATA_SOURCE_ID)
    _install(monkeypatch, fake)
    store = _MemoryMappingStore()
    plan = _small_plan()

    first = reconcile_plan(plan, NotionTracker(".", _config()), store)
    assert (first.created, first.updated, first.unchanged, first.failed) == (4, 0, 0, 0)
    page_ids = sorted(fake.pages)
    assert len(page_ids) == 4
    assert len(fake.page_blocks[page_ids[0]]) == 1
    assert len(fake.writes) == 12

    writes_before = len(fake.writes)
    second = reconcile_plan(plan, NotionTracker(".", _config()), store)
    assert (second.created, second.updated, second.unchanged, second.failed) == (0, 0, 4, 0)
    assert sorted(fake.pages) == page_ids
    assert len(fake.writes) == writes_before


def test_reconciler_dry_run_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeNotion(DATA_SOURCE_ID)
    _install(monkeypatch, fake)
    store = _MemoryMappingStore()
    plan = _small_plan()

    dry = reconcile_plan(plan, NotionTracker(".", _config()), store, dry_run=True)
    assert (dry.created, dry.updated, dry.unchanged, dry.failed) == (4, 0, 0, 0)
    assert fake.pages == {}
    assert fake.writes == []

    reconcile_plan(plan, NotionTracker(".", _config()), store)
    fake.writes.clear()
    pages_before = deepcopy(fake.pages)
    blocks_before = deepcopy(fake.page_blocks)
    revised = deepcopy(plan)
    revised["intent"] = "Mirror the revised plan into Notion"
    revised["waves"][0]["tasks"][0]["title"] = "Rewrite the client"

    changed = reconcile_plan(revised, NotionTracker(".", _config()), store, dry_run=True)
    assert changed.failed == 0
    assert changed.created == 0
    assert changed.updated == 2
    assert fake.writes == []
    assert fake.pages == pages_before
    assert fake.page_blocks == blocks_before
