"""Tests for the guarded dashboard chat model choices route."""

from __future__ import annotations

from typing import Any

from starlette.applications import Starlette
from starlette.testclient import TestClient

from snodo.web import routes_chat_models
from snodo.web.routes_chat import PAGE_TOKEN_HEADER

TOKEN = "page-token-123"
_SECRET = "/very/secret/config-path token-credential"
_MAPPING: dict[str, Any] = {
    "models": [
        {
            "ref": "anthropic/claude-sonnet-4-5",
            "providerID": "anthropic",
            "modelID": "claude-sonnet-4-5",
            "note": "Default choice",
        },
        {
            "ref": "deepseek/deepseek-chat",
            "providerID": "deepseek",
            "modelID": "deepseek-chat",
        },
    ],
    "default": "anthropic/claude-sonnet-4-5",
}


def _client() -> TestClient:
    app = Starlette(routes=routes_chat_models.chat_model_routes())
    app.state.page_token = TOKEN
    return TestClient(app, base_url="http://localhost")


def _headers(token: str = TOKEN) -> dict[str, str]:
    return {PAGE_TOKEN_HEADER: token}


def test_valid_token_returns_the_stubbed_mapping(monkeypatch) -> None:
    monkeypatch.setattr(routes_chat_models, "get_chat_models", lambda: _MAPPING)
    client = _client()

    response = client.get("/api/chat/models", headers=_headers())

    assert response.status_code == 200
    assert response.json() == _MAPPING


def test_missing_or_wrong_token_is_refused(monkeypatch) -> None:
    calls: list[int] = []

    def stub() -> dict[str, Any]:
        calls.append(1)
        return _MAPPING

    monkeypatch.setattr(routes_chat_models, "get_chat_models", stub)
    client = _client()

    missing = client.get("/api/chat/models")
    assert missing.status_code == 403
    assert missing.json() == {"error": "Invalid page token."}
    assert _SECRET not in missing.text

    wrong = client.get("/api/chat/models", headers={PAGE_TOKEN_HEADER: "wrong"})
    assert wrong.status_code == 403
    assert wrong.json() == {"error": "Invalid page token."}
    assert calls == []


def test_route_factory_returns_exactly_one_path() -> None:
    routes = routes_chat_models.chat_model_routes()
    paths = [getattr(route, "path", None) for route in routes]
    assert paths == ["/api/chat/models"]
    assert set(routes[0].methods) <= {"GET", "HEAD"}
    assert "GET" in routes[0].methods


def test_raising_function_returns_fixed_generic_error(monkeypatch) -> None:
    def fail() -> dict[str, Any]:
        raise RuntimeError(f"failed reading {_SECRET}")

    monkeypatch.setattr(routes_chat_models, "get_chat_models", fail)
    client = _client()

    response = client.get("/api/chat/models", headers=_headers())

    assert response.status_code == 500
    assert response.json() == routes_chat_models.ERROR_BODY
    assert _SECRET not in response.text
    assert "RuntimeError" not in response.text
    assert "token-credential" not in response.text
