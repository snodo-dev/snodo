"""Tests for the read-only plan detail route."""

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.routing import Route
from starlette.testclient import TestClient

from snodo.web import routes_plan_detail


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    plan = tmp_path / ".snodo" / "plans" / "example"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text("intent: Example intent\n", encoding="utf-8")
    app = Starlette(routes=[Route("/detail", routes_plan_detail.handler, methods=["GET"])])
    app.state.projects = [SimpleNamespace(name="alpha", path=tmp_path)]
    return TestClient(app)


def test_detail(client: TestClient, tmp_path: Path) -> None:
    response = client.get("/detail", params={"project": "alpha", "plan": "example"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    detail = response.json()
    assert detail["name"] == "example"
    assert detail["intent"] == "Example intent"
    assert {
        "name", "intent", "intent_ref", "intent_text", "integration", "delivery",
        "waves", "tasks", "run_window", "events", "siblings",
    } <= set(detail)
    assert str(tmp_path) not in response.text


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"project": "alpha"}, 400),
        ({"plan": "example"}, 400),
        ({"project": "alpha", "plan": "../example"}, 400),
        ({"project": "unknown", "plan": "example"}, 404),
        ({"project": "alpha", "plan": "unknown"}, 404),
    ],
)
def test_errors(client: TestClient, params: dict, status: int, tmp_path: Path) -> None:
    response = client.get("/detail", params=params)
    assert response.status_code == status
    assert "error" in response.json()
    assert str(tmp_path) not in response.text


def test_builder_runs_in_worker_thread(monkeypatch, tmp_path: Path) -> None:
    loop_thread = None
    builder_thread = None

    async def middleware(request: Request, call_next):
        nonlocal loop_thread
        loop_thread = threading.get_ident()
        return await call_next(request)

    def build(path, name):
        nonlocal builder_thread
        builder_thread = threading.get_ident()
        assert path == tmp_path
        assert name == "example"
        return {"name": name}

    monkeypatch.setattr(routes_plan_detail, "build_plan_detail", build)
    app = Starlette(routes=[Route("/detail", routes_plan_detail.handler, methods=["GET"])])
    app.add_middleware(BaseHTTPMiddleware, dispatch=middleware)
    app.state.projects = [SimpleNamespace(name="alpha", path=tmp_path)]
    response = TestClient(app).get("/detail", params={"project": "alpha", "plan": "example"})
    assert response.status_code == 200
    assert response.json() == {"name": "example"}
    assert loop_thread is not None and builder_thread is not None
    assert builder_thread != loop_thread


def test_two_projects_with_same_folder_name_open_by_path(tmp_path: Path) -> None:
    projects = []
    for folder, intent in (("first", "First intent"), ("second", "Second intent")):
        path = tmp_path / folder / "same"
        plan = path / ".snodo" / "plans" / "example"
        plan.mkdir(parents=True)
        (plan / "plan.yml").write_text(f"intent: {intent}\n", encoding="utf-8")
        projects.append(SimpleNamespace(name="same", path=path))
    app = Starlette(routes=[Route("/detail", routes_plan_detail.handler, methods=["GET"])])
    app.state.projects = projects
    client = TestClient(app)

    for project, intent in zip(projects, ("First intent", "Second intent")):
        response = client.get("/detail", params={"project": str(project.path), "plan": "example"})
        assert response.status_code == 200
        assert response.json()["intent"] == intent

    unknown_name = client.get("/detail", params={"project": "unknown", "plan": "example"})
    unknown_path = client.get(
        "/detail", params={"project": str(tmp_path / "missing"), "plan": "example"}
    )
    assert unknown_path.status_code == 404
    assert unknown_path.json() == unknown_name.json()
