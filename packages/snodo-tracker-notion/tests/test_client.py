import json

import httpx
import pytest

from snodo_tracker_notion.client import (
    DEFAULT_API_VERSION,
    NotionClient,
    NotionError,
)

BEARER = "ntn_super_secret_token"


def _json_body(request: httpx.Request):
    return json.loads(request.content) if request.content else None


def _client(handler, **kwargs):
    return NotionClient(
        BEARER,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_headers_and_api_version():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": "page-1", "url": "https://notion.so/page-1"})

    client = _client(handler)
    try:
        page = client.read_page("page-1")
        assert page == {"id": "page-1", "url": "https://notion.so/page-1"}
        assert len(seen) == 1
        request = seen[0]
        assert request.url == httpx.URL("https://api.notion.com/v1/pages/page-1")
        assert request.headers["Authorization"] == f"Bearer {BEARER}"
        assert request.headers["Notion-Version"] == DEFAULT_API_VERSION
        assert request.headers["Content-Type"] == "application/json"
    finally:
        client.close()


def test_custom_api_version_and_base_url():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": "p"})

    client = _client(
        handler,
        api_version="2025-09-03",
        base_url="https://notion.example.test/",
    )
    try:
        client.read_page("p")
        assert seen[0].headers["Notion-Version"] == "2025-09-03"
        assert str(seen[0].url) == "https://notion.example.test/v1/pages/p"
    finally:
        client.close()


def test_create_page_body_uses_data_source_parent():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": "new-page"})

    client = _client(handler)
    try:
        properties = {"Name": {"title": [{"text": {"content": "Task"}}]}}
        children = [{"object": "block", "type": "paragraph"}]
        page = client.create_page("ds-123", properties, children=children)
        assert page == {"id": "new-page"}
        request = seen[0]
        assert request.method == "POST"
        assert request.url.path == "/v1/pages"
        assert _json_body(request) == {
            "parent": {"type": "data_source_id", "data_source_id": "ds-123"},
            "properties": properties,
            "children": children,
        }

        client.create_page("ds-123", properties)
        assert _json_body(seen[1]) == {
            "parent": {"type": "data_source_id", "data_source_id": "ds-123"},
            "properties": properties,
        }
    finally:
        client.close()


def test_update_read_delete_paths_and_bodies():
    seen = []

    def handler(request):
        seen.append(request)
        if request.method == "DELETE":
            return httpx.Response(200, json={"id": "block-1", "archived": True})
        return httpx.Response(200, json={"id": "page-1", "url": "https://notion.so/page-1"})

    client = _client(handler)
    try:
        properties = {"Status": {"select": {"name": "Doing"}}}
        assert client.update_page("page-1", properties)["id"] == "page-1"
        assert client.read_page("page-1")["url"] == "https://notion.so/page-1"
        assert client.delete_block("block-1")["archived"] is True

        assert seen[0].method == "PATCH"
        assert seen[0].url.path == "/v1/pages/page-1"
        assert _json_body(seen[0]) == {"properties": properties}
        assert seen[1].method == "GET"
        assert seen[1].url.path == "/v1/pages/page-1"
        assert seen[2].method == "DELETE"
        assert seen[2].url.path == "/v1/blocks/block-1"
    finally:
        client.close()


def test_query_pages_follows_pagination():
    seen = []
    responses = [
        {"results": [{"id": "p1"}], "has_more": True, "next_cursor": "cursor-2"},
        {"results": [{"id": "p2"}, {"id": "p3"}], "has_more": True, "next_cursor": "cursor-3"},
        {"results": [{"id": "p4"}], "has_more": False, "next_cursor": None},
    ]

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=responses[len(seen) - 1])

    client = _client(handler)
    try:
        filter_obj = {"property": "Status", "select": {"equals": "Doing"}}
        pages = client.query_pages("ds-123", filter_obj)
        assert [page["id"] for page in pages] == ["p1", "p2", "p3", "p4"]
        assert len(seen) == 3
        for request in seen:
            assert request.method == "POST"
            assert request.url.path == "/v1/data_sources/ds-123/query"
        assert _json_body(seen[0]) == {"page_size": 100, "filter": filter_obj}
        assert _json_body(seen[1]) == {
            "page_size": 100,
            "start_cursor": "cursor-2",
            "filter": filter_obj,
        }
        assert _json_body(seen[2])["start_cursor"] == "cursor-3"
    finally:
        client.close()


def test_query_pages_is_bounded_at_100_pages():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"results": [{"id": f"p{len(calls)}"}], "has_more": True, "next_cursor": "more"},
        )

    client = _client(handler)
    try:
        pages = client.query_pages("ds-123", None)
        assert len(calls) == 100
        assert len(pages) == 100
    finally:
        client.close()


def test_list_blocks_follows_pagination():
    seen = []
    responses = [
        {"results": [{"id": "b1"}], "has_more": True, "next_cursor": "next-1"},
        {"results": [{"id": "b2"}, {"id": "b3"}], "has_more": False, "next_cursor": None},
    ]

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=responses[len(seen) - 1])

    client = _client(handler)
    try:
        blocks = client.list_blocks("page-1")
        assert [block["id"] for block in blocks] == ["b1", "b2", "b3"]
        assert len(seen) == 2
        for request in seen:
            assert request.method == "GET"
            assert request.url.path == "/v1/blocks/page-1/children"
        assert seen[0].url.params["page_size"] == "100"
        assert "start_cursor" not in seen[0].url.params
        assert seen[1].url.params["page_size"] == "100"
        assert seen[1].url.params["start_cursor"] == "next-1"
    finally:
        client.close()


def test_append_blocks_batches_at_100():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"results": []})

    client = _client(handler)
    try:
        blocks = [{"object": "block", "index": i} for i in range(250)]
        client.append_blocks("page-1", blocks)
        assert len(seen) == 3
        batches = [_json_body(request)["children"] for request in seen]
        assert [len(batch) for batch in batches] == [100, 100, 50]
        assert batches[0] == blocks[:100]
        assert batches[1] == blocks[100:200]
        assert batches[2] == blocks[200:]
        for request in seen:
            assert request.method == "PATCH"
            assert request.url.path == "/v1/blocks/page-1/children"
    finally:
        client.close()


def test_retry_on_429_waits_retry_after():
    seen = []
    sleeps = []

    def handler(request):
        seen.append(request)
        if len(seen) <= 2:
            return httpx.Response(429, headers={"Retry-After": "2"}, json={"code": "rate_limited", "message": "slow down"})
        return httpx.Response(200, json={"id": "ok"})

    client = _client(handler, sleep=sleeps.append)
    try:
        assert client.read_page("p") == {"id": "ok"}
        assert len(seen) == 3
        assert sleeps == [2.0, 2.0]
    finally:
        client.close()


def test_retry_after_is_capped_and_defaults_to_one_second():
    sleeps = []
    responses = [
        httpx.Response(429, headers={"Retry-After": "999"}),
        httpx.Response(429, headers={"Retry-After": "garbage"}),
        httpx.Response(429),
        httpx.Response(200, json={"id": "ok"}),
    ]

    def handler(request):
        return responses.pop(0)

    client = _client(handler, sleep=sleeps.append)
    try:
        assert client.read_page("p") == {"id": "ok"}
        assert sleeps == [60.0, 1.0, 1.0]
    finally:
        client.close()


def test_gives_up_after_three_retries():
    seen = []
    sleeps = []

    def handler(request):
        seen.append(request)
        return httpx.Response(429, headers={"Retry-After": "1"}, json={"code": "rate_limited", "message": "still busy"})

    client = _client(handler, sleep=sleeps.append)
    try:
        with pytest.raises(NotionError) as err:
            client.read_page("p")
        assert len(seen) == 4
        assert sleeps == [1.0, 1.0, 1.0]
        assert "read page" in str(err.value)
        assert "HTTP 429" in str(err.value)
        assert "still busy" in str(err.value)
    finally:
        client.close()


def test_4xx_error_carries_notion_message_without_retry():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(400, json={"code": "validation_error", "message": "bad property value"})

    client = _client(handler, sleep=lambda _: pytest.fail("should not sleep"))
    try:
        with pytest.raises(NotionError) as err:
            client.update_page("p", {})
        assert len(seen) == 1
        rendered = str(err.value)
        assert "update page" in rendered
        assert "HTTP 400" in rendered
        assert "bad property value" in rendered
    finally:
        client.close()


def test_error_redacts_token_and_repr_hides_it():
    def handler(request):
        return httpx.Response(
            401,
            json={"code": "unauthorized", "message": f"invalid token {BEARER} supplied"},
        )

    client = _client(handler)
    try:
        with pytest.raises(NotionError) as err:
            client.read_page("p")
        for rendered in (str(err.value), repr(err.value)):
            assert BEARER not in rendered
            assert "[redacted]" in rendered or rendered.startswith("NotionError(")
        assert BEARER not in str(err.value)
        assert "[redacted]" in str(err.value)
        assert BEARER not in repr(client)
    finally:
        client.close()


def test_network_error_has_no_chained_cause():
    def handler(request):
        raise httpx.ReadTimeout(f"secret timeout {BEARER}")

    client = _client(handler)
    try:
        with pytest.raises(NotionError, match="read page.*network error") as err:
            client.read_page("p")
        assert err.value.__cause__ is None
        assert err.value.__suppress_context__ is True
        assert BEARER not in str(err.value)
    finally:
        client.close()
