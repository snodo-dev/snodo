"""Tests for the read-only plan stage route."""

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.testclient import TestClient

from snodo.web import routes_plan_stage
from snodo.web.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    plan = tmp_path / ".snodo" / "plans" / "example"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text(
        "intent: Example intent\nwaves:\n  - id: first\n    tasks: [task1]\n",
        encoding="utf-8",
    )
    app = create_app([SimpleNamespace(name="alpha", path=tmp_path)])
    return TestClient(app, base_url="http://localhost")


@pytest.mark.parametrize(("kind", "ref"), [("plan", "example"), ("wave", "first"), ("task", "task1")])
def test_stage(client: TestClient, tmp_path: Path, kind: str, ref: str) -> None:
    response = client.get("/api/plan/stage", params={
        "project": "alpha", "plan": "example", "kind": kind, "ref": ref,
    })
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["kind"] == kind
    assert response.json()["ref"] == ref
    assert str(tmp_path) not in response.text


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"plan": "example", "kind": "plan", "ref": "example"}, 400),
        ({"project": "alpha", "kind": "plan", "ref": "example"}, 400),
        ({"project": "alpha", "plan": "../example", "kind": "plan", "ref": "example"}, 400),
        ({"project": "alpha", "plan": "example", "ref": "example"}, 400),
        ({"project": "alpha", "plan": "example", "kind": "bad", "ref": "example"}, 400),
        ({"project": "alpha", "plan": "example", "kind": "plan"}, 400),
        ({"project": "alpha", "plan": "example", "kind": "plan", "ref": ""}, 400),
        ({"project": "alpha", "plan": "example", "kind": "agent", "ref": "task1"}, 400),
        ({"project": "alpha", "plan": "example", "kind": "agent", "ref": "task1", "agent": ""}, 400),
        ({"project": "unknown", "plan": "example", "kind": "plan", "ref": "example"}, 404),
        ({"project": "alpha", "plan": "missing", "kind": "plan", "ref": "missing"}, 404),
        ({"project": "alpha", "plan": "example", "kind": "task", "ref": "missing"}, 404),
    ],
)
def test_errors(client: TestClient, params: dict, status: int, tmp_path: Path) -> None:
    response = client.get("/api/plan/stage", params=params)
    assert response.status_code == status
    assert "error" in response.json()
    assert str(tmp_path) not in response.text


def test_agent_builder_runs_in_worker_thread(monkeypatch, tmp_path: Path) -> None:
    loop_thread = None
    builder_thread = None

    async def middleware(request: Request, call_next):
        nonlocal loop_thread
        loop_thread = threading.get_ident()
        return await call_next(request)

    def build(path, name, kind, ref, agent):
        nonlocal builder_thread
        builder_thread = threading.get_ident()
        assert (path, name, kind, ref, agent) == (tmp_path, "example", "agent", "task1", "coder")
        return {"agent": agent}

    monkeypatch.setattr(routes_plan_stage, "build_stage_detail", build)
    app = create_app([SimpleNamespace(name="alpha", path=tmp_path)])
    app.add_middleware(BaseHTTPMiddleware, dispatch=middleware)
    client = TestClient(app, base_url="http://localhost")
    params = {"project": "alpha", "plan": "example", "kind": "agent", "ref": "task1", "agent": "coder"}
    response = client.get("/api/plan/stage", params=params)
    assert response.status_code == 200
    assert response.json() == {"agent": "coder"}
    assert loop_thread is not None and builder_thread is not None
    assert builder_thread != loop_thread
    head = client.head("/api/plan/stage", params=params)
    assert head.status_code == 200
    assert head.content == b""
