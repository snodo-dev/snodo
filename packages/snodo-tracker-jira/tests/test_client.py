import json

import httpx
import pytest

from snodo_tracker_jira.client import JiraClient, JiraError, REST_PATHS


@pytest.fixture(params=["cloud", "datacenter"])
def setup_client(request):
    flavor = request.param
    seen = []
    fields = {"summary": "Task", "description": None, "status": {"name": "Open"}}
    def handler(req):
        seen.append(req)
        if req.url.path.endswith("/transitions") and req.method == "GET":
            return httpx.Response(200, json={"transitions": [{"id": "31", "to": {"name": "Done"}}]})
        if req.url.path.endswith("/transitions"):
            return httpx.Response(204)
        if req.url.path.endswith("/remotelink"):
            return httpx.Response(201, json={})
        if req.method == "POST":
            fields.update(json.loads(req.content)["fields"])
            return httpx.Response(201, json={"key": "ABC-1"})
        if req.method == "PUT":
            fields.update(json.loads(req.content)["fields"])
            return httpx.Response(204)
        if req.url.path.endswith("/search") or req.url.path.endswith("/search/jql"):
            payload = {"issues": [{"key": "ABC-1", "fields": {"summary": "Task", "status": {"name": "Open"}}}]}
            if flavor == "cloud":
                payload.update({"nextPageToken": None, "isLast": True})
            return httpx.Response(200, json=payload)
        return httpx.Response(200, json={"key": "ABC-1", "self": "https://jira.example/rest/api/2/issue/ABC-1", "fields": fields})
    credentials = ("person@example.com", "cloud-secret") if flavor == "cloud" else "dc-secret"
    client = JiraClient("https://jira.example", flavor, credentials, httpx.MockTransport(handler))
    yield client, seen, flavor
    client.close()


def test_operations(setup_client):
    client, seen, flavor = setup_client
    paths = REST_PATHS[flavor]
    assert client.create_issue("ABC", "Task", "Task", "ABC-0", ["x"], {"priority": {"id": "2"}}) == "ABC-1"
    assert client.find_issues_by_label("ABC", "x") == [{"key": "ABC-1", "summary": "Task", "status": "Open"}]
    assert client.read_issue("ABC-1") == {"key": "ABC-1", "status": "Open", "url": "https://jira.example/browse/ABC-1"}
    assert client.move_issue("ABC-1", "Done") is True
    assert client.move_issue("ABC-1", "Missing") is False
    client.add_remote_link("ABC-1", "https://example.org", "External")
    assert [r.url.path for r in seen] == [paths["issues"], paths["search"], paths["issues"] + "/ABC-1", paths["transitions"].format(key="ABC-1"), paths["transitions"].format(key="ABC-1"), paths["transitions"].format(key="ABC-1"), paths["remote_link"].format(key="ABC-1")]
    if flavor == "cloud":
        assert seen[0].headers.get("authorization", "").startswith("Basic ")
    else:
        assert seen[0].headers["authorization"] == "Bearer dc-secret"


@pytest.mark.parametrize("flavor,credential", [("cloud", ("user@example.com", "never-leak")), ("datacenter", "never-leak")])
def test_http_errors_are_safe(flavor, credential):
    def fail(_):
        return httpx.Response(403, json={"errorMessages": ["denied never-leak"]})
    client = JiraClient("https://jira.example", flavor, credential, httpx.MockTransport(fail))
    try:
        with pytest.raises(JiraError) as err:
            client.read_issue("ABC-1")
        for rendered in (str(err.value), repr(err.value)):
            assert "HTTP 403" in rendered
            assert "read issue" in rendered
            assert "never-leak" not in rendered
            assert "Authorization" not in rendered
    finally:
        client.close()


def test_network_error_maps_to_jira_error():
    def fail(_):
        raise httpx.ReadTimeout("secret timeout")
    client = JiraClient("https://jira.example", "datacenter", "secret", httpx.MockTransport(fail))
    try:
        with pytest.raises(JiraError, match="read issue.*network error"):
            client.read_issue("ABC-1")
    finally:
        client.close()


def test_cloud_search_follows_next_page_token():
    calls = []
    def handler(req):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(200, json={"issues": [{"key": "ABC-1", "fields": {"summary": "One", "status": {"name": "Open"}}}], "nextPageToken": "page-2", "isLast": False})
        return httpx.Response(200, json={"issues": [{"key": "ABC-2", "fields": {"summary": "Two", "status": {"name": "Done"}}}], "isLast": True})
    client = JiraClient("https://jira.example", "cloud", ("person@example.com", "token"), httpx.MockTransport(handler))
    try:
        assert [item["key"] for item in client.find_issues_by_label("ABC", "x")] == ["ABC-1", "ABC-2"]
        assert calls[0].url.path == "/rest/api/3/search/jql"
        assert calls[0].url.params["maxResults"] == "100"
        assert calls[1].url.params["nextPageToken"] == "page-2"
    finally:
        client.close()


def test_datacenter_search_path_is_unchanged():
    assert REST_PATHS["datacenter"]["search"] == "/rest/api/2/search"
    assert REST_PATHS["cloud"]["search"] == "/rest/api/3/search/jql"


def test_issue_content_create_and_update(setup_client):
    client, seen, flavor = setup_client
    text = "Some intent.\n\n- First\n- Second"
    payload = client.description_payload(text)
    assert isinstance(payload, dict if flavor == "cloud" else str)
    assert client.create_issue("ABC", "Task", "Original", description=text) == "ABC-1"
    assert json.loads(seen[-1].content)["fields"]["description"] == payload
    assert client.read_issue_content("ABC-1") == {"summary": "Original", "description": payload}
    assert seen[-1].url.params["fields"] == "summary,description"
    client.update_issue("ABC-1", summary="Changed")
    assert json.loads(seen[-1].content) == {"fields": {"summary": "Changed"}}
    assert client.read_issue_content("ABC-1") == {"summary": "Changed", "description": payload}
    client.update_issue("ABC-1", description="")
    assert json.loads(seen[-1].content) == {"fields": {"description": client.description_payload("")}}
    assert client.read_issue_content("ABC-1") == {"summary": "Changed", "description": client.description_payload("")}
    client.update_issue("ABC-1", summary="", description="New text")
    assert json.loads(seen[-1].content) == {"fields": {"summary": "", "description": client.description_payload("New text")}}
    assert seen[-1].url.path == REST_PATHS[flavor]["issues"] + "/ABC-1"


@pytest.mark.parametrize("method", ["update", "content"])
def test_new_operations_redact_errors(method):
    def fail(_):
        return httpx.Response(403, json={"errorMessages": ["denied secret"]})
    client = JiraClient("https://jira.example", "datacenter", "secret", httpx.MockTransport(fail))
    try:
        with pytest.raises(JiraError) as err:
            if method == "update":
                client.update_issue("ABC-1", description="text")
            else:
                client.read_issue_content("ABC-1")
        assert "secret" not in str(err.value)
    finally:
        client.close()
