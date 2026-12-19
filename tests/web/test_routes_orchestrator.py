"""Retirement coverage for the removed dashboard Orchestrator route.

The Orchestrator tab and its read-only route were retired. These cases keep
the route's original test names and assert that GET and HEAD on
/api/orchestrator are no longer registered and writes remain rejected.
"""

from __future__ import annotations

from starlette.testclient import TestClient

from snodo.web.app import create_app


def _client() -> TestClient:
    return TestClient(create_app([]), base_url="http://localhost")


def test_known_project_returns_the_mapping() -> None:
    response = _client().get("/api/orchestrator?project=demo")

    assert response.status_code == 404


def test_unknown_project_returns_404() -> None:
    response = _client().get("/api/orchestrator?project=missing")

    assert response.status_code == 404


def test_missing_project_parameter_returns_400() -> None:
    client = _client()

    assert client.get("/api/orchestrator").status_code == 404
    assert client.get("/api/orchestrator?project=").status_code == 404


def test_post_is_rejected() -> None:
    assert _client().post("/api/orchestrator?project=demo").status_code == 405


def test_head_is_supported() -> None:
    response = _client().head("/api/orchestrator?project=demo")

    assert response.status_code == 404
    assert response.content == b""


def test_module_exception_returns_generic_error_body() -> None:
    response = _client().get("/api/orchestrator?project=demo")

    assert response.status_code == 404
    assert "secret" not in response.text.lower()
    assert "token" not in response.text.lower()
    assert "RuntimeError" not in response.text


def test_route_is_registered_as_read_only() -> None:
    app = create_app([])
    matching = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/orchestrator"
    ]

    assert matching == []
