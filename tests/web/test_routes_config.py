"""Tests for the read-only dashboard Config route and write-route registration."""

from __future__ import annotations

import hashlib
from pathlib import Path

from starlette.testclient import TestClient

from snodo.web import routes_config
from snodo.web.app import create_app
from snodo.web.projects import Project


def _walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)
    else:
        yield value


def _client() -> TestClient:
    return TestClient(create_app([Project("demo", Path("/tmp/demo"))]), base_url="http://localhost")


def test_get_returns_the_projection(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text(
        """
model_selection:
  selector: jev
  objective: cost
  applied_to: [coder]
  scorer: shadow
llm:
  coder:
    max_tool_turns: 12
    timeout_seconds: 900
    silence_timeout_seconds: 120
  validator:
    max_tool_turns: 3
""",
        encoding="utf-8",
    )

    app = create_app([Project("demo", Path("/tmp/demo"))])
    response = TestClient(app, base_url="http://localhost").get("/api/config")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body.pop("etag") == hashlib.sha256((tmp_path / "config.yml").read_bytes()).hexdigest()
    assert body.pop("page_token") == app.state.page_token
    assert body == {
        "available": True,
        "model_selection": {
            "configured": True,
            "selector": "jev",
            "objective": "cost",
            "applied_to": ["coder"],
            "scorer": "shadow",
            "model": None,
            "temperature": 0.0,
            "min_share": 0.0,
            "evidence_window_hours": 3,
        },
        "llm": {
            "coder": {
                "max_tool_turns": 12,
                "timeout_seconds": 900,
                "silence_timeout_seconds": 120,
            },
            "validator": {"max_tool_turns": 3},
        },
    }


def test_response_never_contains_secrets(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    secrets = [
        "sk-provider-secret-value",
        "credential-secret-value",
        "cloud-token-secret-value",
        "https://hooks.secret.example.invalid/abc123",
        "alerts-secret@example.invalid",
        "account-secret-123",
        "https://tracker-secret.example.invalid/org",
    ]
    (tmp_path / "config.yml").write_text(
        f"""
model_selection:
  selector: jev
llm:
  coder:
    max_tool_turns: 8
providers:
  openai:
    api_key: {secrets[0]}
credentials:
  jira:
    api_key: {secrets[1]}
cloud:
  api_key: {secrets[2]}
notifications:
  targets:
    - url: "{secrets[3]}"
      address: {secrets[4]}
  account_id: {secrets[5]}
integrations:
  site: "{secrets[6]}"
""",
        encoding="utf-8",
    )

    response = _client().get("/api/config")

    assert response.status_code == 200
    text = response.text
    walked = [str(item) for item in _walk(response.json())]
    for secret in secrets:
        assert secret not in text
        assert all(secret not in item for item in walked)


def test_unavailable_projection_omits_etag_and_page_token(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text(
        "model_selection:\n  selector: not-a-selector\n", encoding="utf-8"
    )

    response = _client().get("/api/config")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "reason": "User configuration is unavailable.",
    }
    assert "etag" not in response.json()
    assert "page_token" not in response.json()


def test_post_put_and_delete_are_rejected() -> None:
    client = _client()
    assert client.post("/api/config").status_code == 405
    assert client.put("/api/config").status_code == 405
    assert client.patch("/api/config").status_code == 405
    assert client.delete("/api/config").status_code == 405


def test_projection_failure_returns_generic_error_body(monkeypatch) -> None:
    def fail() -> dict:
        raise RuntimeError("secret path /tmp/token-value")

    monkeypatch.setattr(routes_config, "get_config_view", fail)

    response = _client().get("/api/config")

    assert response.status_code == 500
    assert response.json() == routes_config.ERROR_BODY
    assert "secret" not in response.text.lower()
    assert "token" not in response.text.lower()
    assert "RuntimeError" not in response.text


def test_route_is_registered_as_read_only() -> None:
    app = create_app([])
    matching = [
        route
        for route in app.routes
        if getattr(route, "path", None) == "/api/config"
    ]
    assert len(matching) == 1
    assert set(matching[0].methods) <= {"GET", "HEAD"}
    assert "GET" in matching[0].methods


def test_write_routes_are_registered_as_post_only() -> None:
    app = create_app([])
    for path in ("/api/config/preview", "/api/config/save"):
        matching = [
            route
            for route in app.routes
            if getattr(route, "path", None) == path
        ]
        assert len(matching) == 1
        assert set(matching[0].methods) == {"POST"}
