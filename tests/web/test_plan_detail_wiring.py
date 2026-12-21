"""Integration tests for the dashboard plan detail route."""

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from snodo.web.app import create_app
from snodo.web.projects import Project


@pytest.fixture
def client(tmp_path: Path):
    plan = tmp_path / ".snodo" / "plans" / "example"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text("intent: Example intent\n", encoding="utf-8")
    with TestClient(create_app([Project("alpha", tmp_path)]), base_url="http://localhost") as client:
        yield client


def test_plan_detail(client: TestClient) -> None:
    params = {"project": "alpha", "plan": "example"}
    response = client.get("/api/plan", params=params)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["name"] == "example"
    assert response.json()["intent"] == "Example intent"
    head = client.head("/api/plan", params=params)
    assert head.status_code == 200
    assert head.content == b""


def test_plan_detail_refuses_post(client: TestClient) -> None:
    assert client.post("/api/plan").status_code == 405


def test_plan_detail_refuses_foreign_host(client: TestClient) -> None:
    assert client.get("/api/plan", headers={"host": "evil.example"}).status_code == 400
