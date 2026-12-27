import json

import httpx
import pytest

from snodo_tracker_linear.client import (
    DEFAULT_ENDPOINT,
    DEFAULT_LABEL_COLOR,
    LinearClient,
    LinearError,
)

CREDENTIAL = "lin_super_secret_token"


def _json_body(request: httpx.Request):
    return json.loads(request.content) if request.content else None


def _client(handler, **kwargs):
    return LinearClient(
        CREDENTIAL,
        "api_key",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def _gql(data):
    return httpx.Response(200, json={"data": data})


def test_api_key_uses_raw_authorization_header_and_posts_to_default_endpoint():
    seen = []

    def handler(request):
        seen.append(request)
        return _gql(
            {
                "issue": {
                    "title": "T",
                    "description": "D",
                    "url": "https://linear.app/issue/ENG-1",
                    "state": {"id": "s1", "name": "Todo"},
                }
            }
        )

    client = _client(handler)
    try:
        client.read_issue("ENG-1")
        assert len(seen) == 1
        request = seen[0]
        assert request.method == "POST"
        assert str(request.url) == DEFAULT_ENDPOINT
        assert request.headers["Authorization"] == CREDENTIAL
        assert request.headers["Content-Type"] == "application/json"
        body = _json_body(request)
        assert body["variables"] == {"id": "ENG-1"}
        assert "issue(id: $id)" in body["query"]
    finally:
        client.close()


def test_oauth_uses_bearer_authorization_header_and_custom_endpoint():
    seen = []

    def handler(request):
        seen.append(request)
        return _gql(
            {
                "issue": {
                    "title": "T",
                    "description": None,
                    "url": "u",
                    "state": {"id": "s1", "name": "Todo"},
                }
            }
        )

    client = LinearClient(
        CREDENTIAL,
        "oauth",
        endpoint="https://linear.example.test/graphql",
        transport=httpx.MockTransport(handler),
    )
    try:
        client.read_issue("ENG-1")
        request = seen[0]
        assert str(request.url) == "https://linear.example.test/graphql"
        assert request.headers["Authorization"] == f"Bearer {CREDENTIAL}"
    finally:
        client.close()


def test_invalid_auth_kind_is_rejected():
    with pytest.raises(ValueError):
        LinearClient(CREDENTIAL, "bogus")


def test_find_team_pages_through_teams_and_states():
    seen = []
    responses = [
        _gql(
            {
                "teams": {
                    "nodes": [
                        {
                            "id": "team-other",
                            "key": "OTH",
                            "states": {
                                "nodes": [
                                    {"id": "o1", "name": "Todo", "type": "unstarted"}
                                ],
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                            },
                        }
                    ],
                    "pageInfo": {"hasNextPage": True, "endCursor": "team-cursor-2"},
                }
            }
        ),
        _gql(
            {
                "teams": {
                    "nodes": [
                        {
                            "id": "team-1",
                            "key": "ENG",
                            "states": {
                                "nodes": [
                                    {"id": "s1", "name": "Todo", "type": "unstarted"},
                                    {"id": "s2", "name": "In Progress", "type": "started"},
                                ],
                                "pageInfo": {"hasNextPage": True, "endCursor": "state-cursor-2"},
                            },
                        }
                    ],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                }
            }
        ),
        _gql(
            {
                "team": {
                    "id": "team-1",
                    "states": {
                        "nodes": [{"id": "s3", "name": "Done", "type": "completed"}],
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    },
                }
            }
        ),
    ]

    def handler(request):
        seen.append(request)
        return responses[len(seen) - 1]

    client = _client(handler)
    try:
        team = client.find_team("ENG")
        assert team == {
            "id": "team-1",
            "states": [
                {"id": "s1", "name": "Todo", "type": "unstarted"},
                {"id": "s2", "name": "In Progress", "type": "started"},
                {"id": "s3", "name": "Done", "type": "completed"},
            ],
        }
        assert len(seen) == 3
        first = _json_body(seen[0])["variables"]
        second = _json_body(seen[1])["variables"]
        third = _json_body(seen[2])["variables"]
        assert first == {"first": 50, "after": None}
        assert second == {"first": 50, "after": "team-cursor-2"}
        assert third == {"id": "team-1", "first": 50, "after": "state-cursor-2"}
        assert "team(id: $id)" in _json_body(seen[2])["query"]
    finally:
        client.close()


def test_find_issue_by_label_hit():
    seen = []

    def handler(request):
        seen.append(request)
        return _gql(
            {
                "issues": {
                    "nodes": [
                        {
                            "id": "issue-1",
                            "identifier": "ENG-12",
                            "url": "https://linear.app/team/issue/ENG-12",
                        },
                        {
                            "id": "issue-2",
                            "identifier": "ENG-13",
                            "url": "https://linear.app/team/issue/ENG-13",
                        },
                    ],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                }
            }
        )

    client = _client(handler)
    try:
        issue = client.find_issue_by_label("snodo-ref-abc")
        assert issue == {
            "id": "issue-1",
            "identifier": "ENG-12",
            "url": "https://linear.app/team/issue/ENG-12",
        }
        body = _json_body(seen[0])
        assert body["variables"] == {
            "label": "snodo-ref-abc",
            "first": 50,
            "after": None,
        }
        assert "labels: { name: { eq: $label } }" in body["query"]
    finally:
        client.close()


def test_find_issue_by_label_miss_returns_none():
    seen = []
    responses = [
        _gql(
            {
                "issues": {
                    "nodes": [],
                    "pageInfo": {"hasNextPage": True, "endCursor": "c2"},
                }
            }
        ),
        _gql(
            {
                "issues": {
                    "nodes": [],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                }
            }
        ),
    ]

    def handler(request):
        seen.append(request)
        return responses[len(seen) - 1]

    client = _client(handler)
    try:
        assert client.find_issue_by_label("missing") is None
        assert len(seen) == 2
        assert _json_body(seen[1])["variables"]["after"] == "c2"
    finally:
        client.close()


def test_ensure_label_returns_existing_label_without_creating():
    seen = []

    def handler(request):
        seen.append(request)
        return _gql(
            {
                "issueLabels": {
                    "nodes": [{"id": "label-1", "name": "snodo-ref-abc"}],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                }
            }
        )

    client = _client(handler)
    try:
        assert client.ensure_label("team-1", "snodo-ref-abc") == "label-1"
        assert len(seen) == 1
        body = _json_body(seen[0])
        assert "issueLabelCreate" not in body["query"]
        assert body["variables"] == {
            "name": "snodo-ref-abc",
            "first": 50,
            "after": None,
        }
    finally:
        client.close()


def test_ensure_label_creates_missing_label_for_team():
    seen = []
    responses = [
        _gql(
            {
                "issueLabels": {
                    "nodes": [],
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                }
            }
        ),
        _gql(
            {
                "issueLabelCreate": {
                    "success": True,
                    "issueLabel": {"id": "label-new"},
                }
            }
        ),
    ]

    def handler(request):
        seen.append(request)
        return responses[len(seen) - 1]

    client = _client(handler)
    try:
        assert client.ensure_label("team-1", "snodo-ref-abc") == "label-new"
        assert len(seen) == 2
        body = _json_body(seen[1])
        assert "issueLabelCreate(input: $input)" in body["query"]
        assert body["variables"]["input"] == {
            "name": "snodo-ref-abc",
            "color": DEFAULT_LABEL_COLOR,
            "teamId": "team-1",
        }
    finally:
        client.close()


def test_create_issue_sends_parent_labels_and_state_when_given():
    seen = []

    def handler(request):
        seen.append(request)
        return _gql(
            {
                "issueCreate": {
                    "success": True,
                    "issue": {
                        "id": "issue-1",
                        "identifier": "ENG-12",
                        "url": "https://linear.app/team/issue/ENG-12",
                    },
                }
            }
        )

    client = _client(handler)
    try:
        issue = client.create_issue(
            "team-1",
            "Task title",
            "Task body",
            parent_id="parent-1",
            label_ids=("label-1", "label-2"),
            state_id="state-1",
        )
        assert issue == {
            "id": "issue-1",
            "identifier": "ENG-12",
            "url": "https://linear.app/team/issue/ENG-12",
        }
        assert _json_body(seen[0])["variables"]["input"] == {
            "teamId": "team-1",
            "title": "Task title",
            "description": "Task body",
            "parentId": "parent-1",
            "labelIds": ["label-1", "label-2"],
            "stateId": "state-1",
        }

        client.create_issue("team-1", "Only required", "Body")
        assert _json_body(seen[1])["variables"]["input"] == {
            "teamId": "team-1",
            "title": "Only required",
            "description": "Body",
        }
    finally:
        client.close()


def test_update_issue_sends_only_given_fields():
    seen = []

    def handler(request):
        seen.append(request)
        return _gql(
            {
                "issueUpdate": {
                    "success": True,
                    "issue": {
                        "id": "issue-1",
                        "identifier": "ENG-12",
                        "url": "u",
                    },
                }
            }
        )

    client = _client(handler)
    try:
        client.update_issue("issue-1", title="New title", state_id="state-2")
        body = _json_body(seen[0])
        assert body["variables"] == {
            "id": "issue-1",
            "input": {"title": "New title", "stateId": "state-2"},
        }
        assert "issueUpdate(id: $id, input: $input)" in body["query"]

        client.update_issue("issue-1", description="New body")
        assert _json_body(seen[1])["variables"] == {
            "id": "issue-1",
            "input": {"description": "New body"},
        }
    finally:
        client.close()


def test_read_issue_returns_title_description_url_and_state():
    def handler(request):
        return _gql(
            {
                "issue": {
                    "title": "Title",
                    "description": "Body",
                    "url": "https://linear.app/team/issue/ENG-12",
                    "state": {"id": "state-1", "name": "In Progress"},
                }
            }
        )

    client = _client(handler)
    try:
        assert client.read_issue("ENG-12") == {
            "title": "Title",
            "description": "Body",
            "url": "https://linear.app/team/issue/ENG-12",
            "state": {"id": "state-1", "name": "In Progress"},
        }
    finally:
        client.close()


def test_add_attachment_sends_issue_url_and_title():
    seen = []

    def handler(request):
        seen.append(request)
        return _gql(
            {
                "attachmentCreate": {
                    "success": True,
                    "attachment": {"id": "att-1"},
                }
            }
        )

    client = _client(handler)
    try:
        client.add_attachment(
            "issue-1",
            "https://github.com/org/repo/issues/5",
            "GitHub issue",
        )
        body = _json_body(seen[0])
        assert "attachmentCreate(input: $input)" in body["query"]
        assert body["variables"]["input"] == {
            "issueId": "issue-1",
            "title": "GitHub issue",
            "url": "https://github.com/org/repo/issues/5",
        }
    finally:
        client.close()


def test_http_200_with_errors_raises_linear_error():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "errors": [
                    {
                        "message": "issue not found",
                        "extensions": {"code": "NOT_FOUND"},
                    }
                ]
            },
        )

    client = _client(handler)
    try:
        with pytest.raises(LinearError) as err:
            client.read_issue("ENG-404")
        rendered = str(err.value)
        assert "read issue" in rendered
        assert "issue not found" in rendered
    finally:
        client.close()


def test_mutation_success_false_raises_linear_error():
    def handler(request):
        return _gql(
            {
                "issueUpdate": {
                    "success": False,
                    "issue": None,
                }
            }
        )

    client = _client(handler)
    try:
        with pytest.raises(LinearError, match="update issue.*not successful"):
            client.update_issue("issue-1", title="x")
    finally:
        client.close()


def test_retry_on_429_waits_retry_after():
    seen = []
    sleeps = []

    def handler(request):
        seen.append(request)
        if len(seen) <= 2:
            return httpx.Response(
                429,
                headers={"Retry-After": "2"},
                json={
                    "errors": [
                        {
                            "message": "slow down",
                            "extensions": {"code": "RATELIMITED"},
                        }
                    ]
                },
            )
        return _gql({"issueUpdate": {"success": True, "issue": {"id": "i"}}})

    client = _client(handler, sleep=sleeps.append)
    try:
        client.update_issue("issue-1", title="x")
        assert len(seen) == 3
        assert sleeps == [2.0, 2.0]
    finally:
        client.close()


def test_ratelimited_graphql_error_on_200_is_retried():
    seen = []
    sleeps = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(
                200,
                headers={"Retry-After": "3"},
                json={
                    "errors": [
                        {
                            "message": "rate limited",
                            "extensions": {"code": "RATELIMITED"},
                        }
                    ]
                },
            )
        return _gql({"issueUpdate": {"success": True, "issue": {"id": "i"}}})

    client = _client(handler, sleep=sleeps.append)
    try:
        client.update_issue("issue-1", title="x")
        assert len(seen) == 2
        assert sleeps == [3.0]
    finally:
        client.close()


def test_retry_after_is_capped_and_defaults_to_one_second():
    sleeps = []
    responses = [
        httpx.Response(429, headers={"Retry-After": "999"}),
        httpx.Response(429, headers={"Retry-After": "garbage"}),
        httpx.Response(429),
        _gql({"issueUpdate": {"success": True, "issue": {"id": "i"}}}),
    ]

    def handler(request):
        return responses.pop(0)

    client = _client(handler, sleep=sleeps.append)
    try:
        client.update_issue("issue-1", title="x")
        assert sleeps == [60.0, 1.0, 1.0]
    finally:
        client.close()


def test_gives_up_after_three_retries():
    seen = []
    sleeps = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            429,
            headers={"Retry-After": "1"},
            json={
                "errors": [
                    {
                        "message": "still busy",
                        "extensions": {"code": "RATELIMITED"},
                    }
                ]
            },
        )

    client = _client(handler, sleep=sleeps.append)
    try:
        with pytest.raises(LinearError) as err:
            client.read_issue("ENG-1")
        assert len(seen) == 4
        assert sleeps == [1.0, 1.0, 1.0]
        rendered = str(err.value)
        assert "read issue" in rendered
        assert "HTTP 429" in rendered
        assert "still busy" in rendered
    finally:
        client.close()


def test_error_redacts_token_and_repr_hides_it():
    def handler(request):
        return httpx.Response(
            401,
            json={
                "errors": [
                    {
                        "message": f"invalid token {CREDENTIAL} supplied",
                        "extensions": {"code": "AUTHENTICATION_ERROR"},
                    }
                ]
            },
        )

    client = _client(handler)
    try:
        with pytest.raises(LinearError) as err:
            client.read_issue("ENG-1")
        rendered = str(err.value)
        assert CREDENTIAL not in rendered
        assert "[redacted]" in rendered
        assert CREDENTIAL not in repr(client)
    finally:
        client.close()


def test_network_error_has_no_chained_cause():
    def handler(request):
        raise httpx.ReadTimeout(f"secret timeout {CREDENTIAL}")

    client = _client(handler)
    try:
        with pytest.raises(LinearError, match="read issue.*network error") as err:
            client.read_issue("ENG-1")
        assert err.value.__cause__ is None
        assert err.value.__suppress_context__ is True
        assert CREDENTIAL not in str(err.value)
    finally:
        client.close()
