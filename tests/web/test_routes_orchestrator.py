"""Tests for the read-only dashboard Orchestrator route."""

from __future__ import annotations

import json
from pathlib import Path

from starlette.testclient import TestClient
import yaml

from snodo.web import routes_orchestrator
from snodo.web.app import create_app
from snodo.web.projects import Project


REPO_ROOT = Path(__file__).resolve().parents[2]


def _valid_protocol() -> str:
    source = (REPO_ROOT / ".snodo" / "protocol.yml").read_text(encoding="utf-8")
    protocol = yaml.safe_load(source)
    producer = protocol["modes"][0]
    producer["concurrency"] = 1
    producer["validators"] = ["security", "architecture"]
    second = dict(producer)
    second.update(
        mode_id="reviewer",
        name="Reviewer",
        tools=["read"],
        validators=["architecture"],
    )
    protocol["modes"] = [producer, second]
    unused = dict(protocol["validators"][0])
    unused.update(validator_id="unused", criteria=["Not assigned to a mode"])
    protocol["validators"].append(unused)
    protocol["initial_mode"] = "producer"
    return yaml.safe_dump(protocol, sort_keys=False)


def _write_protocol(project_root: Path) -> None:
    path = project_root / ".snodo" / "protocol.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_valid_protocol(), encoding="utf-8")


def _client(projects: list[Project]) -> TestClient:
    return TestClient(create_app(projects), base_url="http://localhost")


def test_known_project_returns_the_mapping(tmp_path) -> None:
    _write_protocol(tmp_path)
    client = _client([Project("demo", tmp_path)])

    response = client.get("/api/orchestrator?project=demo")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    result = response.json()
    assert set(result) == {"label", "mode", "tools", "launch"}
    assert result["mode"] == {"id": "producer", "found": True}
    assert result["launch"]["program"] == "opencode"
    assert str(tmp_path) not in response.text
    assert str(tmp_path) not in json.dumps(result)


def test_unknown_project_returns_404(tmp_path) -> None:
    _write_protocol(tmp_path)
    client = _client([Project("demo", tmp_path)])

    response = client.get("/api/orchestrator?project=missing")

    assert response.status_code == 404
    assert response.json() == {"error": "Project not found."}


def test_missing_project_parameter_returns_400(tmp_path) -> None:
    _write_protocol(tmp_path)
    client = _client([Project("demo", tmp_path)])

    assert client.get("/api/orchestrator").status_code == 400
    assert client.get("/api/orchestrator?project=").status_code == 400


def test_post_is_rejected(tmp_path) -> None:
    _write_protocol(tmp_path)
    client = _client([Project("demo", tmp_path)])

    assert client.post("/api/orchestrator?project=demo").status_code == 405


def test_head_is_supported(tmp_path) -> None:
    _write_protocol(tmp_path)
    client = _client([Project("demo", tmp_path)])

    response = client.head("/api/orchestrator?project=demo")

    assert response.status_code == 200
    assert response.content == b""


def test_module_exception_returns_generic_error_body(tmp_path, monkeypatch) -> None:
    _write_protocol(tmp_path)

    def fail(_root):
        raise RuntimeError(f"secret path {tmp_path}/token-value")

    monkeypatch.setattr(routes_orchestrator, "orchestrator_view", fail)
    client = _client([Project("demo", tmp_path)])

    response = client.get("/api/orchestrator?project=demo")

    assert response.status_code == 500
    assert response.json() == routes_orchestrator.ERROR_BODY
    assert str(tmp_path) not in response.text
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
    assert len(matching) == 1
    assert set(matching[0].methods) <= {"GET", "HEAD"}
    assert "GET" in matching[0].methods
