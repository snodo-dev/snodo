"""Small credential-safe Notion REST client for the tracker plugin."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote

import httpx
from snodo.trackers.base import TrackerError

DEFAULT_BASE_URL = "https://api.notion.com"
DEFAULT_API_VERSION = "2026-03-11"
REQUEST_TIMEOUT = 20.0
MAX_PAGES = 100
MAX_BLOCKS_PER_REQUEST = 100
MAX_RETRIES = 3
DEFAULT_RETRY_AFTER = 1.0
MAX_RETRY_AFTER = 60.0


class NotionError(TrackerError):
    """A Notion operation failed without retaining request credentials."""


class NotionClient:
    """Notion REST API client with injectable transport and sleep for tests."""

    def __init__(
        self,
        token: str,
        api_version: str = DEFAULT_API_VERSION,
        base_url: str = DEFAULT_BASE_URL,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_version = api_version
        self._secrets: list[str] = [str(token)]
        self._sleep = sleep
        self._client = httpx.Client(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Notion-Version": api_version,
                "Content-Type": "application/json",
            },
            transport=transport,
            timeout=httpx.Timeout(REQUEST_TIMEOUT),
        )

    def create_page(
        self,
        data_source_id: str,
        properties: Mapping[str, Any],
        children: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "parent": {"type": "data_source_id", "data_source_id": data_source_id},
            "properties": dict(properties),
        }
        if children is not None:
            payload["children"] = children
        return self._request("create page", "POST", "/v1/pages", json=payload)

    def update_page(self, page_id: str, properties: Mapping[str, Any]) -> dict[str, Any]:
        return self._request(
            "update page",
            "PATCH",
            f"/v1/pages/{quote(page_id, safe='')}",
            json={"properties": dict(properties)},
        )

    def read_page(self, page_id: str) -> dict[str, Any]:
        return self._request(
            "read page",
            "GET",
            f"/v1/pages/{quote(page_id, safe='')}",
        )

    def query_pages(
        self,
        data_source_id: str,
        filter: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        path = f"/v1/data_sources/{quote(data_source_id, safe='')}/query"
        results: list[dict[str, Any]] = []
        payload: dict[str, Any] = {"page_size": 100}
        if filter is not None:
            payload["filter"] = dict(filter)
        for _ in range(MAX_PAGES):
            page = self._request("query pages", "POST", path, json=payload)
            results.extend(page.get("results", []))
            cursor = page.get("next_cursor")
            if not page.get("has_more") or not cursor:
                break
            payload = {"page_size": 100, "start_cursor": str(cursor)}
            if filter is not None:
                payload["filter"] = dict(filter)
        return results

    def list_blocks(self, page_id: str) -> list[dict[str, Any]]:
        path = f"/v1/blocks/{quote(page_id, safe='')}/children"
        results: list[dict[str, Any]] = []
        params: dict[str, str | int] = {"page_size": 100}
        for _ in range(MAX_PAGES):
            page = self._request("list blocks", "GET", path, params=params)
            results.extend(page.get("results", []))
            cursor = page.get("next_cursor")
            if not page.get("has_more") or not cursor:
                break
            params = {"page_size": 100, "start_cursor": str(cursor)}
        return results

    def append_blocks(
        self,
        page_id: str,
        blocks: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        path = f"/v1/blocks/{quote(page_id, safe='')}/children"
        responses: list[dict[str, Any]] = []
        for start in range(0, len(blocks), MAX_BLOCKS_PER_REQUEST):
            batch = blocks[start : start + MAX_BLOCKS_PER_REQUEST]
            responses.append(
                self._request(
                    "append blocks",
                    "PATCH",
                    path,
                    json={"children": batch},
                )
            )
        return responses

    def delete_block(self, block_id: str) -> dict[str, Any]:
        return self._request(
            "delete block",
            "DELETE",
            f"/v1/blocks/{quote(block_id, safe='')}",
        )

    def close(self) -> None:
        self._client.close()

    def _retry_after(self, response: httpx.Response) -> float:
        raw = response.headers.get("Retry-After")
        if raw is None:
            return DEFAULT_RETRY_AFTER
        try:
            seconds = float(int(raw.strip()))
        except (TypeError, ValueError):
            return DEFAULT_RETRY_AFTER
        if seconds < 0:
            return DEFAULT_RETRY_AFTER
        return min(seconds, MAX_RETRY_AFTER)

    def _detail(self, response: httpx.Response) -> str:
        try:
            payload = response.json()
            detail = str(payload.get("message", "")) if isinstance(payload, Mapping) else ""
        except (ValueError, AttributeError):
            detail = ""
        for secret in self._secrets:
            if secret:
                detail = detail.replace(secret, "[redacted]")
        return detail

    def _request(self, operation: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response: httpx.Response | None = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = self._client.request(method, path, **kwargs)
            except httpx.HTTPError:
                raise NotionError(f"Notion {operation} failed (network error)") from None
            if response.status_code != 429 or attempt == MAX_RETRIES:
                break
            self._sleep(self._retry_after(response))
        assert response is not None
        if not response.is_success:
            detail = self._detail(response)
            suffix = f": {detail}" if detail else ""
            raise NotionError(
                f"Notion {operation} failed (HTTP {response.status_code}){suffix}"
            )
        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {}
