"""Tests for the read-only plan links route."""

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.routing import Route
from starlette.testclient import TestClient

from snodo.web import routes_plan_links


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = Starlette(routes=[Route("/links", routes_plan_links.handler, methods=["GET", "HEAD"])])
    app.state.projects = [SimpleNamespace(name="alpha", path=tmp_path)]
    return TestClient(app)


def test_empty_links(client: TestClient, tmp_path: Path) -> None:
    response = client.get("/links", params={"project": "alpha", "plan": "example"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"upstream": [], "downstream": []}
    assert str(tmp_path) not in response.text


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({}, 400),
        ({"project": "alpha"}, 400),
        ({"plan": "example"}, 400),
        ({"project": "alpha", "plan": "../example"}, 400),
        ({"project": "unknown", "plan": "example"}, 404),
    ],
)
def test_errors(client: TestClient, params: dict, status: int, tmp_path: Path) -> None:
    response = client.get("/links", params=params)
    assert response.status_code == status
    assert "error" in response.json()
    assert str(tmp_path) not in response.text


def test_builders_run_in_worker_threads(monkeypatch, tmp_path: Path) -> None:
    loop_thread = None
    builder_threads = []
    projects = [SimpleNamespace(name="alpha", path=tmp_path)]

    async def middleware(request: Request, call_next):
        nonlocal loop_thread
        loop_thread = threading.get_ident()
        return await call_next(request)

    def build(label):
        def builder(actual_projects, path, name):
            builder_threads.append(threading.get_ident())
            assert actual_projects is projects
            assert path == tmp_path
            assert name == "example"
            return [{"message_id": label}]
        return builder

    monkeypatch.setattr(routes_plan_links, "upstream_links", build("up"))
    monkeypatch.setattr(routes_plan_links, "downstream_links", build("down"))
    app = Starlette(routes=[Route("/links", routes_plan_links.handler, methods=["GET"])])
    app.add_middleware(BaseHTTPMiddleware, dispatch=middleware)
    app.state.projects = projects
    response = TestClient(app).get("/links", params={"project": "alpha", "plan": "example"})
    assert response.status_code == 200
    assert response.json() == {"upstream": [{"message_id": "up"}], "downstream": [{"message_id": "down"}]}
    assert str(tmp_path) not in response.text
    assert loop_thread is not None and len(builder_threads) == 2
    assert all(thread != loop_thread for thread in builder_threads)
