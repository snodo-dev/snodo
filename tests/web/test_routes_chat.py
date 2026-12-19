"""Tests for the guarded dashboard chat routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.testclient import TestClient

from snodo.web import routes_chat
from snodo.web.chat_opencode import ChatOpencodeStatus
from snodo.web.projects import Project

TOKEN = "page-token-123"
_SECRET = "/very/secret/opencode-path token-credential"


class FakeManager:
    """In-memory stand-in for ChatProcessManager with no child process."""

    def __init__(self) -> None:
        self.started: list[tuple[str, Any, str | None]] = []
        self.stop_calls = 0
        self.running: tuple[str, str] | None = None
        self.fail: str | None = None

    def _maybe_fail(self, operation: str) -> None:
        if self.fail == operation:
            raise RuntimeError(f"boom {_SECRET}")

    def start(self, project_name: str, project_root: Any, model: str | None = None) -> dict[str, Any]:
        self._maybe_fail("start")
        self.started.append((project_name, project_root, model))
        self.running = (project_name, "2.6.4")
        return self.status()

    def stop(self) -> None:
        self._maybe_fail("stop")
        self.stop_calls += 1
        self.running = None

    def status(self) -> dict[str, Any]:
        self._maybe_fail("status")
        if self.running is None:
            return {"running": False, "project": None, "version": None}
        project, version = self.running
        return {"running": True, "project": project, "version": version}


def _detect() -> ChatOpencodeStatus:
    return ChatOpencodeStatus(
        found=True,
        version="2.6.4",
        major=2,
        supported=True,
        message="",
        path=_SECRET,
    )


def _client(tmp_path: Path, manager: FakeManager | None = None) -> tuple[TestClient, FakeManager, Project]:
    manager = manager or FakeManager()
    project = Project("demo", tmp_path)
    app = Starlette(routes=routes_chat.chat_routes())
    app.state.projects = [project]
    app.state.page_token = TOKEN
    app.state.chat_manager = manager
    return TestClient(app, base_url="http://localhost"), manager, project


def _headers(token: str = TOKEN) -> dict[str, str]:
    return {routes_chat.PAGE_TOKEN_HEADER: token}


def test_status_reports_opencode_state_project_and_token(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(routes_chat, "detect_chat_opencode", _detect)
    client, manager, _ = _client(tmp_path)

    first = client.get("/api/chat/status")
    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"opencode", "running", "project", "page_token"}
    assert body["opencode"] == {
        "found": True,
        "version": "2.6.4",
        "major": 2,
        "supported": True,
        "message": "",
    }
    assert body["running"] is False
    assert body["project"] is None
    assert body["page_token"] == TOKEN
    assert str(tmp_path) not in first.text
    assert _SECRET not in first.text

    assert client.post("/api/chat/start", json={"project": "demo"}, headers=_headers()).status_code == 200
    second = client.get("/api/chat/status")
    assert second.json()["running"] is True
    assert second.json()["project"] == "demo"
    assert manager.running is not None


def test_status_head_and_wrong_methods(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(routes_chat, "detect_chat_opencode", _detect)
    client, _, _ = _client(tmp_path)

    assert client.head("/api/chat/status").status_code == 200
    assert client.post("/api/chat/status").status_code == 405
    assert client.get("/api/chat/start").status_code == 405
    assert client.get("/api/chat/stop").status_code == 405


def test_missing_or_wrong_token_is_refused_on_start_stop_and_forward(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(routes_chat, "detect_chat_opencode", _detect)
    client, manager, _ = _client(tmp_path)

    calls: list[tuple[str, str, Any]] = []

    async def fake_forward(request, upstream_path, current_manager):
        from starlette.responses import JSONResponse

        calls.append((request.method, upstream_path, current_manager))
        return JSONResponse({"ok": True})

    monkeypatch.setattr(routes_chat, "forward_request", fake_forward)

    cases = [
        ("post", "/api/chat/start", {"json": {"project": "demo"}}),
        ("post", "/api/chat/stop", {}),
        ("get", "/api/chat/oc/api/session", {}),
        ("post", "/api/chat/oc/api/session/ses_1/prompt", {"json": {}}),
        ("patch", "/api/chat/oc/api/session/ses_1", {"json": {}}),
    ]
    for method, path, kwargs in cases:
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 403
        assert response.json() == routes_chat.TOKEN_ERROR_BODY
        assert _SECRET not in response.text
        wrong = getattr(client, method)(path, headers={"X-Snodo-Page-Token": "wrong"}, **kwargs)
        assert wrong.status_code == 403
        assert wrong.json() == routes_chat.TOKEN_ERROR_BODY

    assert manager.started == []
    assert manager.stop_calls == 0
    assert calls == []


def test_unknown_project_is_refused_without_starting(tmp_path) -> None:
    client, manager, _ = _client(tmp_path)

    response = client.post(
        "/api/chat/start",
        json={"project": "missing"},
        headers=_headers(),
    )

    assert response.status_code == 404
    assert response.json() == routes_chat.PROJECT_NOT_FOUND_BODY
    assert manager.started == []
    assert str(tmp_path) not in response.text
    assert _SECRET not in response.text


def test_start_requires_valid_json_and_project(tmp_path) -> None:
    client, manager, _ = _client(tmp_path)

    assert client.post("/api/chat/start", content=b"not-json", headers=_headers()).status_code == 400
    assert client.post("/api/chat/start", json=[], headers=_headers()).status_code == 400
    assert client.post("/api/chat/start", json={}, headers=_headers()).status_code == 400
    assert client.post("/api/chat/start", json={"project": 1}, headers=_headers()).status_code == 400
    assert manager.started == []


def test_invalid_model_names_are_refused(tmp_path) -> None:
    client, manager, _ = _client(tmp_path)
    invalid = [
        "has space",
        "line\nbreak",
        "tab\tvalue",
        "semi;colon",
        "with/slash ok?",
        "é",
        "x" * (routes_chat.MODEL_NAME_MAX_LENGTH + 1),
        ["list"],
        7,
    ]
    for model in invalid:
        response = client.post(
            "/api/chat/start",
            json={"project": "demo", "model": model},
            headers=_headers(),
        )
        assert response.status_code == 400, model
        assert response.json() == routes_chat.INVALID_MODEL_BODY
        assert manager.started == []


def test_start_then_stop_uses_the_manager(tmp_path) -> None:
    client, manager, project = _client(tmp_path)

    started = client.post(
        "/api/chat/start",
        json={"project": "demo", "model": "provider/model-1.2:x_y"},
        headers=_headers(),
    )
    assert started.status_code == 200
    assert started.json() == {
        "running": True,
        "project": "demo",
        "version": "2.6.4",
    }
    assert manager.started == [("demo", project.path, "provider/model-1.2:x_y")]
    assert str(tmp_path) not in started.text

    stopped = client.post("/api/chat/stop", headers=_headers())
    assert stopped.status_code == 200
    assert stopped.json() == {
        "running": False,
        "project": None,
        "version": None,
    }
    assert manager.stop_calls == 1

    without_model = client.post(
        "/api/chat/start",
        json={"project": "demo"},
        headers=_headers(),
    )
    assert without_model.status_code == 200
    assert manager.started[-1] == ("demo", project.path, None)


def test_manager_error_is_generic_and_does_not_leak(tmp_path) -> None:
    class ErrorManager(FakeManager):
        def start(self, project_name, project_root, model=None):
            return {"error": f"secret {_SECRET} {project_root}"}

    client, _, _ = _client(tmp_path, ErrorManager())

    response = client.post(
        "/api/chat/start",
        json={"project": "demo"},
        headers=_headers(),
    )

    assert response.status_code == 400
    assert response.json() == routes_chat.START_ERROR_BODY
    assert _SECRET not in response.text
    assert str(tmp_path) not in response.text


def test_forwarding_strips_prefix_and_keeps_method_query_and_body(tmp_path, monkeypatch) -> None:
    client, manager, _ = _client(tmp_path)
    recorded: list[dict[str, Any]] = []

    async def fake_forward(request, upstream_path, current_manager):
        from starlette.responses import JSONResponse

        recorded.append(
            {
                "method": request.method,
                "path": upstream_path,
                "query": list(request.query_params.multi_items()),
                "body": await request.body(),
                "manager": current_manager,
            }
        )
        return JSONResponse({"upstream": upstream_path})

    monkeypatch.setattr(routes_chat, "forward_request", fake_forward)

    session = client.get(
        "/api/chat/oc/api/session?project=demo&limit=10",
        headers=_headers(),
    )
    assert session.status_code == 200
    assert session.json() == {"upstream": "/api/session"}
    assert recorded[-1] == {
        "method": "GET",
        "path": "/api/session",
        "query": [("project", "demo"), ("limit", "10")],
        "body": b"",
        "manager": manager,
    }

    event = client.get("/api/chat/oc/api/event?types=message", headers=_headers())
    assert event.status_code == 200
    assert recorded[-1]["path"] == "/api/event"
    assert recorded[-1]["method"] == "GET"
    assert recorded[-1]["query"] == [("types", "message")]

    prompt = client.post(
        "/api/chat/oc/api/session/ses_1/prompt",
        json={"text": "hello"},
        headers=_headers(),
    )
    assert prompt.status_code == 200
    assert recorded[-1]["path"] == "/api/session/ses_1/prompt"
    assert recorded[-1]["method"] == "POST"
    assert json.loads(recorded[-1]["body"]) == {"text": "hello"}

    patch = client.patch(
        "/api/chat/oc/api/session/ses_1",
        json={"title": "renamed"},
        headers=_headers(),
    )
    assert patch.status_code == 200
    assert recorded[-1]["path"] == "/api/session/ses_1"
    assert recorded[-1]["method"] == "PATCH"


def test_no_secret_or_path_in_any_error_body(tmp_path, monkeypatch) -> None:
    def fail_detect():
        raise RuntimeError(f"detect failed at {_SECRET} {tmp_path}")

    monkeypatch.setattr(routes_chat, "detect_chat_opencode", fail_detect)
    client, manager, _ = _client(tmp_path)

    status = client.get("/api/chat/status")
    assert status.status_code == 500
    assert status.json() == routes_chat.ERROR_BODY

    async def fail_forward(request, upstream_path, current_manager):
        raise RuntimeError(f"forward failed {_SECRET} {tmp_path}")

    monkeypatch.setattr(routes_chat, "forward_request", fail_forward)

    # Detection failure body is already sanitized; now manager and forward failures.
    monkeypatch.setattr(routes_chat, "detect_chat_opencode", _detect)
    manager.fail = "start"
    start = client.post("/api/chat/start", json={"project": "demo"}, headers=_headers())
    assert start.status_code == 500
    assert start.json() == routes_chat.ERROR_BODY

    manager.fail = "stop"
    stop = client.post("/api/chat/stop", headers=_headers())
    assert stop.status_code == 500
    assert stop.json() == routes_chat.ERROR_BODY

    manager.fail = "status"
    status_manager = client.get("/api/chat/status")
    assert status_manager.status_code == 500
    assert status_manager.json() == routes_chat.ERROR_BODY

    manager.fail = None
    forward = client.get("/api/chat/oc/api/info", headers=_headers())
    assert forward.status_code == 500
    assert forward.json() == routes_chat.PROXY_ERROR_BODY

    for response in (status, start, stop, status_manager, forward):
        assert _SECRET not in response.text
        assert str(tmp_path) not in response.text
        assert "RuntimeError" not in response.text
        assert "token-credential" not in response.text


def test_route_factory_returns_expected_paths(tmp_path) -> None:
    routes = routes_chat.chat_routes()
    paths = [getattr(route, "path", None) for route in routes]
    assert paths == [
        "/api/chat/status",
        "/api/chat/start",
        "/api/chat/stop",
        "/api/chat/oc/{path:path}",
    ]
    app = Starlette(routes=routes)
    app.state.projects = []
    app.state.page_token = TOKEN
    app.state.chat_manager = FakeManager()
    client = TestClient(app, base_url="http://localhost")
    assert client.get("/api/chat/status").status_code == 200
