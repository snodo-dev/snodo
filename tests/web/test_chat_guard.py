"""Tests for the dashboard request guard around the chat routes."""

from __future__ import annotations

from typing import Any

import pytest
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from snodo.web import app as dashboard_app
from snodo.web import routes_chat
from snodo.web.chat_opencode import ChatOpencodeStatus
from snodo.web.chat_process import ChatProcessManager
from snodo.web.projects import Project

TOKEN = "page-token-for-guard"


class FakeManager:
    """In-memory stand-in for ChatProcessManager with no child process."""

    def __init__(self) -> None:
        self.started: list[tuple[str, Any, str | None]] = []
        self.stop_calls = 0

    def start(self, project_name: str, project_root: Any, model: str | None = None) -> dict[str, Any]:
        self.started.append((project_name, project_root, model))
        return {"running": True, "project": project_name, "version": "2.6.4"}

    def stop(self) -> None:
        self.stop_calls += 1

    def status(self) -> dict[str, Any]:
        return {"running": False, "project": None, "version": None}


def _detect() -> ChatOpencodeStatus:
    return ChatOpencodeStatus(
        found=True,
        version="2.6.4",
        major=2,
        supported=True,
        message="",
        path="/secret/opencode",
    )


def _headers(token: str = TOKEN, **extra: str) -> dict[str, str]:
    return {routes_chat.PAGE_TOKEN_HEADER: token, **extra}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(routes_chat, "detect_chat_opencode", _detect)
    application = dashboard_app.create_app([Project("demo", tmp_path)])
    application.state.page_token = TOKEN
    application.state.chat_manager = FakeManager()
    return application


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


def test_create_app_creates_a_chat_manager_per_application():
    first = dashboard_app.create_app([])
    second = dashboard_app.create_app([])

    assert isinstance(first.state.chat_manager, ChatProcessManager)
    assert isinstance(second.state.chat_manager, ChatProcessManager)
    assert first.state.chat_manager is not second.state.chat_manager


def test_chat_routes_are_registered_and_status_is_readable(client, app):
    response = client.get("/api/chat/status")

    assert response.status_code == 200
    body = response.json()
    assert body["page_token"] == TOKEN
    assert body["running"] is False


def test_chat_post_and_patch_pass_the_guard(client, app, monkeypatch):
    calls: list[dict[str, Any]] = []

    async def fake_forward(request, upstream_path, current_manager):
        calls.append(
            {
                "method": request.method,
                "path": upstream_path,
                "body": await request.body(),
                "manager": current_manager,
            }
        )
        return JSONResponse({"ok": True})

    monkeypatch.setattr(routes_chat, "forward_request", fake_forward)

    started = client.post(
        "/api/chat/start",
        json={"project": "demo"},
        headers=_headers(),
    )
    assert started.status_code == 200
    assert app.state.chat_manager.started == [("demo", app.state.projects[0].path, None)]

    stopped = client.post("/api/chat/stop", headers=_headers())
    assert stopped.status_code == 200
    assert app.state.chat_manager.stop_calls == 1

    prompt = client.post(
        "/api/chat/oc/api/session/ses_1/prompt",
        json={"text": "hello"},
        headers=_headers(),
    )
    assert prompt.status_code == 200
    assert calls[-1]["method"] == "POST"
    assert calls[-1]["path"] == "/api/session/ses_1/prompt"

    patch = client.patch(
        "/api/chat/oc/api/session/ses_1",
        json={"title": "renamed"},
        headers=_headers(),
    )
    assert patch.status_code == 200
    assert calls[-1]["method"] == "PATCH"
    assert calls[-1]["path"] == "/api/session/ses_1"


def test_chat_empty_body_is_allowed_for_post_and_patch(client, monkeypatch):
    calls: list[str] = []

    async def fake_forward(request, upstream_path, current_manager):
        calls.append(request.method)
        return JSONResponse({"ok": True})

    monkeypatch.setattr(routes_chat, "forward_request", fake_forward)

    stop = client.post("/api/chat/stop", headers=_headers())
    assert stop.status_code == 200

    interrupt = client.post("/api/chat/oc/api/session/ses_1/interrupt", headers=_headers())
    assert interrupt.status_code == 200

    patch = client.patch("/api/chat/oc/api/session/ses_1", headers=_headers())
    assert patch.status_code == 200
    assert calls == ["POST", "PATCH"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/chat/start"),
        ("post", "/api/chat/oc/api/session/ses_1/prompt"),
        ("patch", "/api/chat/oc/api/session/ses_1"),
    ],
)
def test_chat_rejects_mismatched_origin(client, app, monkeypatch, method, path):
    called = False

    async def fake_forward(request, upstream_path, current_manager):
        nonlocal called
        called = True
        return JSONResponse({"ok": True})

    monkeypatch.setattr(routes_chat, "forward_request", fake_forward)
    response = getattr(client, method)(
        path,
        json={"project": "demo"},
        headers=_headers(origin="http://evil.example"),
    )

    assert response.status_code == 403
    assert "Invalid Origin" in response.text
    assert app.state.chat_manager.started == []
    assert called is False


def test_chat_accepts_matching_origin(client):
    response = client.post(
        "/api/chat/stop",
        headers=_headers(origin="http://localhost"),
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/api/chat/start"),
        ("post", "/api/chat/oc/api/session/ses_1/prompt"),
        ("patch", "/api/chat/oc/api/session/ses_1"),
    ],
)
@pytest.mark.parametrize(
    "extra_headers",
    [{"content-type": "text/plain"}, {}],
)
def test_chat_rejects_non_json_body(client, app, monkeypatch, method, path, extra_headers):
    called = False

    async def fake_forward(request, upstream_path, current_manager):
        nonlocal called
        called = True
        return JSONResponse({"ok": True})

    monkeypatch.setattr(routes_chat, "forward_request", fake_forward)
    response = getattr(client, method)(
        path,
        content=b"not-json",
        headers=_headers(**extra_headers),
    )

    assert response.status_code == 415
    assert "JSON" in response.text
    assert app.state.chat_manager.started == []
    assert called is False


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/chat/status"),
        ("post", "/api/chat/stop"),
        ("patch", "/api/chat/oc/api/session/ses_1"),
    ],
)
def test_chat_rejects_non_loopback_host(client, method, path):
    kwargs = {"json": {}} if method in {"post", "patch"} else {}
    response = getattr(client, method)(
        path,
        headers=_headers(host="evil.example"),
        **kwargs,
    )
    assert response.status_code == 400
    assert "Invalid Host" in response.text


@pytest.mark.parametrize("method", ["DELETE", "PUT", "OPTIONS", "TRACE"])
def test_chat_rejects_other_methods(client, method):
    response = client.request(
        method,
        "/api/chat/oc/api/session/ses_1",
        headers=_headers(),
    )
    assert response.status_code == 405


def test_method_widening_is_limited_to_the_chat_prefix(client):
    assert client.post("/api/projects", json={}).status_code == 405
    assert client.patch("/api/projects", json={}).status_code == 405
    assert client.put("/api/chat", json={}).status_code == 405
    assert client.post("/api/chat", json={}).status_code == 405
    assert client.post("/api/chatty/status", json={}).status_code == 405
    assert client.post("/api/protocol/preview", content=b"{}", headers={"content-type": "text/plain"}).status_code == 415
    assert client.post("/api/protocol/preview", content=b"").status_code == 415


def test_chat_manager_is_stopped_on_shutdown(tmp_path):
    manager = FakeManager()
    application = dashboard_app.create_app([Project("demo", tmp_path)])
    application.state.chat_manager = manager

    with TestClient(application, base_url="http://localhost"):
        assert manager.stop_calls == 0

    assert manager.stop_calls == 1
