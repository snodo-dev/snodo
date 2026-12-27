import httpx
import pytest
from snodo.intent_sources.base import IntentSourceError, SourceItem
from snodo_source_github.client import GithubClient

API_URL = "https://api.github.com"
BEARER = "ghp_super_secret_token"


def _issue(number: int, **overrides):
    payload = {
        "number": number,
        "title": f"Issue {number}",
        "body": f"Body {number}",
        "html_url": f"https://github.com/owner/repo/issues/{number}",
        "updated_at": "2026-01-02T03:04:05Z",
        "user": {"login": "octocat"},
        "author_association": "CONTRIBUTOR",
    }
    payload.update(overrides)
    return payload


def _client(handler, token=BEARER):
    return GithubClient(API_URL, token=token, transport=httpx.MockTransport(handler))


def test_list_issues_maps_fields_and_headers():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[_issue(7)])

    client = _client(handler)
    try:
        items = client.list_issues("owner/repo", ["bug", "help wanted"], 1)
    finally:
        client.close()

    assert items == [
        SourceItem(
            external_id="7",
            title="Issue 7",
            body="Body 7",
            url="https://github.com/owner/repo/issues/7",
            updated_at="2026-01-02T03:04:05Z",
            author="octocat",
            author_role="CONTRIBUTOR",
        )
    ]
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "GET"
    assert request.url == httpx.URL(
        "https://api.github.com/repos/owner/repo/issues"
        "?state=open&sort=updated&direction=desc"
        "&per_page=1&page=1&labels=bug%2Chelp+wanted"
    )
    assert request.headers["Accept"] == "application/vnd.github+json"
    assert request.headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert request.headers["Authorization"] == f"Bearer {BEARER}"


def test_pull_requests_are_skipped_and_null_body_becomes_empty():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) > 1:
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            json=[
                _issue(1, body=None, user=None, author_association=None),
                _issue(2, pull_request={"url": "https://api.github.com/pulls/2"}),
                _issue(3),
            ],
        )

    client = _client(handler)
    try:
        items = client.list_issues("owner/repo", None, 10)
    finally:
        client.close()

    assert [item.external_id for item in items] == ["1", "3"]
    assert items[0].body == ""
    assert items[0].author is None
    assert items[0].author_role is None


def test_labels_are_one_comma_separated_parameter_and_absent_when_empty():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[])

    client = _client(handler)
    try:
        client.list_issues("owner/repo", ["one", "two"], 5)
        client.list_issues("owner/repo", [], 5)
    finally:
        client.close()

    assert seen[0].url.params["labels"] == "one,two"
    assert seen[0].url.params.get_list("labels") == ["one,two"]
    assert "labels" not in seen[1].url.params
    assert seen[1].url.params["per_page"] == "5"


def test_authorization_header_only_when_token_given():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[_issue(1)])

    with_token = _client(handler)
    try:
        with_token.list_issues("owner/repo", None, 1)
    finally:
        with_token.close()
    without_token = _client(handler, token=None)
    try:
        without_token.list_issues("owner/repo", None, 1)
    finally:
        without_token.close()

    assert "Authorization" in seen[0].headers
    assert "Authorization" not in seen[1].headers


def test_pagination_stops_at_limit_or_empty_page():
    seen = []
    pages = [
        [_issue(1), _issue(2)],
        [_issue(3), _issue(4)],
        [],
    ]

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=pages[len(seen) - 1])

    client = _client(handler)
    try:
        items = client.list_issues("owner/repo", None, 3)
    finally:
        client.close()

    assert [item.external_id for item in items] == ["1", "2", "3"]
    assert [request.url.params["page"] for request in seen] == ["1", "2"]
    assert seen[0].url.params["per_page"] == "3"
    assert seen[1].url.params["per_page"] == "1"


def test_pagination_continues_past_a_page_of_only_pull_requests():
    seen = []
    pages = [
        [_issue(1, pull_request={}), _issue(2, pull_request={})],
        [_issue(3)],
        [],
    ]

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=pages[len(seen) - 1])

    client = _client(handler)
    try:
        items = client.list_issues("owner/repo", None, 2)
    finally:
        client.close()

    assert [item.external_id for item in items] == ["3"]
    assert len(seen) == 3


def test_pagination_stops_on_empty_page():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[])

    client = _client(handler)
    try:
        assert client.list_issues("owner/repo", None, 5) == []
    finally:
        client.close()
    assert len(seen) == 1


def test_rate_limit_failure_message():
    def handler(request):
        return httpx.Response(
            403,
            headers={"X-RateLimit-Remaining": "0"},
            json={"message": "API rate limit exceeded"},
        )

    client = _client(handler)
    try:
        with pytest.raises(IntentSourceError) as err:
            client.list_issues("owner/repo", None, 5)
    finally:
        client.close()
    assert "rate limit" in str(err.value).lower()
    assert "403" in str(err.value)


def test_retry_after_429_is_reported_as_rate_limit():
    def handler(request):
        return httpx.Response(
            429, headers={"Retry-After": "60"}, json={"message": "slow down"}
        )

    client = _client(handler)
    try:
        with pytest.raises(IntentSourceError) as err:
            client.list_issues("owner/repo", None, 5)
    finally:
        client.close()
    assert "GitHub rate limit was reached" in str(err.value)


def test_error_redacts_token_from_error_body():
    def handler(request):
        return httpx.Response(
            401,
            json={"message": f"bad credentials for token {BEARER}"},
        )

    client = _client(handler)
    try:
        with pytest.raises(IntentSourceError) as err:
            client.list_issues("owner/repo", None, 5)
    finally:
        client.close()
    assert BEARER not in str(err.value)
    assert "[redacted]" in str(err.value)
    assert "401" in str(err.value)
