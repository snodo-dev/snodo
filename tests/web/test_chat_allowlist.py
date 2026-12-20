from __future__ import annotations

import pytest

from snodo.web.chat_allowlist import (
    AllowlistDecision,
    allowed_query_keys,
    check_request,
    is_allowed,
)


ALLOWED_ROUTES: list[tuple[str, str, str, set[str]]] = [
    ("GET", "/api/info", "/api/info", set()),
    ("GET", "/api/project", "/api/project", set()),
    (
        "GET",
        "/api/session",
        "/api/session",
        {"project", "limit", "order", "cursor", "archived", "parentID", "search"},
    ),
    ("POST", "/api/session", "/api/session", set()),
    ("GET", "/api/session/ses_123-A", "/api/session/{sessionID}", set()),
    ("PATCH", "/api/session/ses_123-A", "/api/session/{sessionID}", set()),
    (
        "GET",
        "/api/session/ses_123-A/message",
        "/api/session/{sessionID}/message",
        {"limit", "order", "cursor", "type"},
    ),
    ("POST", "/api/session/ses_123-A/prompt", "/api/session/{sessionID}/prompt", set()),
    ("POST", "/api/session/ses_123-A/model", "/api/session/{sessionID}/model", set()),
    (
        "POST",
        "/api/session/ses_123-A/interrupt",
        "/api/session/{sessionID}/interrupt",
        {"resume"},
    ),
    ("GET", "/api/session/ses_123-A/permission", "/api/session/{sessionID}/permission", set()),
    (
        "POST",
        "/api/session/ses_123-A/permission/req_1-a/reply",
        "/api/session/{sessionID}/permission/{requestID}/reply",
        set(),
    ),
    ("GET", "/api/session/ses_123-A/form", "/api/session/{sessionID}/form", set()),
    (
        "POST",
        "/api/session/ses_123-A/form/frm_1-a/reply",
        "/api/session/{sessionID}/form/{formID}/reply",
        set(),
    ),
    ("GET", "/api/model", "/api/model", set()),
    ("GET", "/api/event", "/api/event", {"types"}),
]


@pytest.mark.parametrize(("method", "path", "template", "query_keys"), ALLOWED_ROUTES)
def test_every_allowed_pair_passes(
    method: str, path: str, template: str, query_keys: set[str]
) -> None:
    assert is_allowed(method, path) is True
    assert is_allowed(method, path, {}) is True
    assert is_allowed(method, path, dict.fromkeys(query_keys, "x")) is True
    decision = check_request(method, path, dict.fromkeys(query_keys, "x"))
    assert decision == AllowlistDecision(
        allowed=True,
        matched_route=f"{method} {template}",
        refused_query_keys=(),
    )
    assert decision.dropped_query_keys == ()


@pytest.mark.parametrize(("method", "path", "template", "query_keys"), ALLOWED_ROUTES)
def test_each_allowed_query_key_passes_alone(
    method: str, path: str, template: str, query_keys: set[str]
) -> None:
    for key in query_keys:
        assert is_allowed(method, path, {key: "1"}) is True


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/session/ses_1/model"),
        ("GET", "/api/session/ses_1/agent"),
        ("POST", "/api/session/ses_1/agent"),
        ("GET", "/api/provider"),
        ("GET", "/api/provider/anthropic"),
    ],
)
def test_session_model_route_allows_only_post(method: str, path: str) -> None:
    assert is_allowed(method, path) is (method == "POST" and path == "/api/session/ses_1/model")


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "a.b",
        "a%2eb",
        "a/b",
        "a\\b",
        "a b",
        "a@b",
        "a+b",
        "a:b",
        "a*b",
        "\u00e9",
        "a\x00b",
    ],
)
def test_session_model_route_refuses_unsafe_session_ids(bad_id: str) -> None:
    assert is_allowed("POST", f"/api/session/{bad_id}/model") is False


def test_parameter_segment_accepts_letters_digits_underscore_and_hyphen() -> None:
    for session_id in ("abc", "ABC", "123", "a_b", "a-b", "aB0_-z"):
        assert is_allowed("GET", f"/api/session/{session_id}") is True


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/shell"),
        ("POST", "/api/shell"),
        ("GET", "/api/pty"),
        ("POST", "/api/pty"),
        ("GET", "/api/experimental"),
        ("GET", "/api/experimental/tool"),
        ("GET", "/api/fs/read"),
        ("GET", "/api/fs/list"),
        ("POST", "/api/fs/write"),
        ("GET", "/api/credential"),
        ("POST", "/api/credential"),
        ("GET", "/api/worktree"),
        ("POST", "/api/worktree"),
        ("GET", "/api/config"),
        ("PATCH", "/api/config"),
        ("GET", "/api/rpc"),
        ("POST", "/api/rpc"),
        ("GET", "/api/session/ses_1/shell"),
        ("POST", "/api/session/ses_1/shell"),
        ("DELETE", "/api/session/ses_1"),
        ("GET", "/api/auth"),
        ("POST", "/api/auth/login"),
        ("POST", "/api/auth/logout"),
        ("GET", "/api/authenticate"),
        ("GET", "/auth"),
    ],
)
def test_unreachable_routes_are_refused(method: str, path: str) -> None:
    assert is_allowed(method, path) is False
    decision = check_request(method, path)
    assert decision.allowed is False
    assert decision.matched_route is None


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/info"),
        ("HEAD", "/api/info"),
        ("DELETE", "/api/info"),
        ("PUT", "/api/project"),
        ("PATCH", "/api/session"),
        ("DELETE", "/api/session"),
        ("PUT", "/api/session/ses_1"),
        ("POST", "/api/session/ses_1"),
        ("GET", "/api/session/ses_1/prompt"),
        ("GET", "/api/session/ses_1/model"),
        ("PATCH", "/api/session/ses_1/message"),
        ("GET", "/api/session/ses_1/interrupt"),
        ("POST", "/api/session/ses_1/permission"),
        ("GET", "/api/session/ses_1/permission/req_1/reply"),
        ("POST", "/api/session/ses_1/form"),
        ("GET", "/api/session/ses_1/form/frm_1/reply"),
        ("POST", "/api/event"),
        ("DELETE", "/api/event"),
        ("get", "/api/info"),
        ("Post", "/api/session"),
        ("patch", "/api/session/ses_1"),
    ],
)
def test_other_methods_on_allowed_paths_are_refused(method: str, path: str) -> None:
    assert is_allowed(method, path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/info/extra",
        "/api/project/extra",
        "/api/session/ses_1/extra",
        "/api/session/ses_1/message/extra",
        "/api/session/ses_1/permission/req_1/reply/extra",
        "/api/session/ses_1/form/frm_1/reply/extra",
        "/api/event/extra",
    ],
)
def test_extra_path_segments_are_refused(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    "path",
    [
        "//api/info",
        "/api//info",
        "/api/session//message",
        "/api/session/ses_1//message",
        "/api/session/ses_1/permission//reply",
        "/api/session/ses_1/form//reply",
    ],
)
def test_empty_path_segments_are_refused(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/./info",
        "/api/session/../session",
        "/api/session/./message",
        "/api/session/ses_1/..",
        "/api/session/ses_1/.",
        "/api/session/ses.1",
        "/api/session/..",
        "/api/session/.",
        "/api/../api/event",
    ],
)
def test_dot_segments_and_dotted_ids_are_refused(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api%2Finfo",
        "/api%2finfo",
        "/api/session%2Fses_1",
        "/api/session/ses_1%2fmessage",
        "/api/session/%2e%2e",
        "/api/session/%2E%2E",
        "/api/session/%2e",
        "/api/session/ses%5f1",
        "/api/session/ses_1/%2e%2e/shell",
        "/api/session/ses_1/message%00",
        "/api%00/info",
    ],
)
def test_percent_encoded_slashes_dots_and_bytes_are_refused(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api\\info",
        "/api/session\\ses_1",
        "/api/session/ses_1\\message",
        "/api/session/ses_1\\..\\shell",
        "/api/info\x00",
        "/api/session/ses_1/message\x00",
        "/api/session/ses\x00_1",
    ],
)
def test_backslashes_and_null_bytes_are_refused(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/api/info/",
        "/api/project/",
        "/api/session/",
        "/api/session/ses_1/",
        "/api/session/ses_1/message/",
        "/api/session/ses_1/prompt/",
        "/api/event/",
    ],
)
def test_trailing_slash_variants_are_refused(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    "path",
    [
        "/API/info",
        "/api/INFO",
        "/api/Project",
        "/api/Session",
        "/api/session/ses_1/Message",
        "/api/session/ses_1/Permission",
        "/api/session/ses_1/Form",
        "/api/Event",
        "/api/session/ses_1/permission/req_1/Reply",
    ],
)
def test_fixed_segment_case_must_match_exactly(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    "session_id",
    [
        "",
        "a.b",
        "a%2eb",
        "a/b",
        "a\\b",
        "a b",
        "a@b",
        "a+b",
        "a:b",
        "a*b",
        "é",
        "a\x00b",
    ],
)
def test_unsafe_parameter_segments_are_refused(session_id: str) -> None:
    assert is_allowed("GET", f"/api/session/{session_id}") is False
    assert is_allowed("POST", f"/api/session/{session_id}/prompt") is False


@pytest.mark.parametrize("path", ["", "/", "api/info", "/info", "/api", "/other/api/info"])
def test_paths_outside_the_api_prefix_are_refused(path: str) -> None:
    assert is_allowed("GET", path) is False


@pytest.mark.parametrize(
    ("method", "path", "template", "query"),
    [
        ("GET", "/api/session", "/api/session", {"shell": "1"}),
        ("GET", "/api/session", "/api/session", {"project": "p", "extra": "1"}),
        ("GET", "/api/session", "/api/session", {"Project": "p"}),
        ("GET", "/api/session/ses_1/message", "/api/session/{sessionID}/message", {"project": "p"}),
        ("POST", "/api/session/ses_1/interrupt", "/api/session/{sessionID}/interrupt", {"limit": "1"}),
        ("GET", "/api/event", "/api/event", {"limit": "1"}),
        ("GET", "/api/info", "/api/info", {"anything": "1"}),
        ("POST", "/api/session", "/api/session", {"project": "p"}),
        ("GET", "/api/session/ses_1", "/api/session/{sessionID}", {"project": "p"}),
        ("POST", "/api/session/ses_1/prompt", "/api/session/{sessionID}/prompt", {"type": "text"}),
        ("GET", "/api/session/ses_1/permission", "/api/session/{sessionID}/permission", {"requestID": "1"}),
        ("GET", "/api/session/ses_1/form", "/api/session/{sessionID}/form", {"formID": "1"}),
        (
            "POST",
            "/api/session/ses_1/permission/req_1/reply",
            "/api/session/{sessionID}/permission/{requestID}/reply",
            {"reply": "x"},
        ),
        (
            "POST",
            "/api/session/ses_1/form/frm_1/reply",
            "/api/session/{sessionID}/form/{formID}/reply",
            {"answer": "x"},
        ),
    ],
)
def test_query_keys_outside_the_route_allowlist_are_refused(
    method: str, path: str, template: str, query: dict[str, str]
) -> None:
    assert is_allowed(method, path, query) is False
    decision = check_request(method, path, query)
    assert decision.allowed is False
    assert decision.matched_route == f"{method} {template}"
    assert decision.refused_query_keys == tuple(
        sorted(key for key in query if key not in allowed_query_keys(method, path))
    )


def test_decision_reports_refused_and_dropped_query_keys() -> None:
    decision = check_request(
        "GET", "/api/session", {"project": "p", "shell": "1", "pty": "2"}
    )
    assert decision == AllowlistDecision(
        allowed=False,
        matched_route="GET /api/session",
        refused_query_keys=("pty", "shell"),
    )
    assert decision.dropped_query_keys == ("pty", "shell")


def test_matched_route_is_kept_when_query_refuses() -> None:
    decision = check_request("GET", "/api/event", {"types": "a", "bad": "1"})
    assert decision.allowed is False
    assert decision.matched_route == "GET /api/event"
    assert decision.refused_query_keys == ("bad",)


def test_allowed_query_keys_lists_only_allowlisted_routes() -> None:
    assert allowed_query_keys("GET", "/api/session") == frozenset(
        {"project", "limit", "order", "cursor", "archived", "parentID", "search"}
    )
    assert allowed_query_keys("GET", "/api/info") == frozenset()
    assert allowed_query_keys("DELETE", "/api/session") is None
    assert allowed_query_keys("GET", "/api/shell") is None


def test_query_mapping_is_not_mutated_and_check_is_pure() -> None:
    query = {"project": "p"}
    before = dict(query)
    assert is_allowed("GET", "/api/session", query) is True
    assert query == before

    refused = {"project": "p", "shell": "1"}
    before_refused = dict(refused)
    decision = check_request("GET", "/api/session", refused)
    assert decision.allowed is False
    assert refused == before_refused
    assert check_request("GET", "/api/session", refused) == decision


def test_invalid_argument_shapes_return_refusal_without_raising() -> None:
    assert is_allowed(None, "/api/info") is False  # type: ignore[arg-type]
    assert is_allowed("GET", None) is False  # type: ignore[arg-type]
    assert is_allowed("GET", "/api/info", ["project"]) is False  # type: ignore[arg-type]
    assert check_request("GET", "/api/info").allowed is True
