
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from snodo.web import routes_identity
from snodo.web.app import create_app
from snodo.web.projects import Project


@pytest.mark.parametrize(
    ("resolved", "expected"),
    [
        (("github.com/snodo-dev/snodo", "remote"), {
            "name": "snodo", "remote": "github.com/snodo-dev/snodo",
            "project_id": "github.com/snodo-dev/snodo", "restart_needed": False,
        }),
        (("local:abc123", "local"), {
            "name": "checkout", "remote": "local", "project_id": "local:abc123",
            "restart_needed": False,
        }),
    ],
)
def test_identity_route_uses_resolved_identity(monkeypatch, tmp_path, resolved, expected):
    project_path = tmp_path / "checkout"
    project_path.mkdir()
    monkeypatch.setattr(routes_identity.project, "resolve_project_id", lambda _path: resolved)

    response = TestClient(create_app([Project("checkout", project_path)]), base_url="http://localhost").get("/api/identity")

    assert response.status_code == 200
    assert response.json() == expected


def test_identity_resolution_failure_falls_back_to_folder_and_local(monkeypatch, tmp_path):
    project_path = tmp_path / "checkout"
    project_path.mkdir()

    def fail(_path):
        raise RuntimeError("git unavailable")

    monkeypatch.setattr(routes_identity.project, "resolve_project_id", fail)
    response = TestClient(create_app([Project("checkout", project_path)]), base_url="http://localhost").get("/api/identity")

    assert response.status_code == 200
    assert response.json()["name"] == "checkout"
    assert response.json()["remote"] == "local"


def test_identity_route_does_not_modify_snodo_directory(monkeypatch, tmp_path):
    project_path = tmp_path / "checkout"
    state = project_path / ".snodo"
    state.mkdir(parents=True)
    marker = state / "keep"
    marker.write_text("unchanged")
    before = sorted((path.relative_to(state), path.read_bytes() if path.is_file() else None)
                    for path in state.rglob("*"))
    monkeypatch.setattr(routes_identity.project, "resolve_project_id", lambda _path: ("local:id", "local"))

    TestClient(create_app([Project("checkout", project_path)]), base_url="http://localhost").get("/api/identity")

    after = sorted((path.relative_to(state), path.read_bytes() if path.is_file() else None)
                   for path in state.rglob("*"))
    assert after == before
def test_identity_project_query_selects_one_project(monkeypatch, tmp_path):
    alpha_path = tmp_path / "alpha"
    beta_path = tmp_path / "beta"
    alpha_path.mkdir()
    beta_path.mkdir()

    def resolve(path):
        if Path(path) == beta_path:
            return ("github.com/snodo-dev/beta", "remote")
        return ("github.com/snodo-dev/alpha", "remote")

    monkeypatch.setattr(routes_identity.project, "resolve_project_id", resolve)
    app = create_app([Project("alpha", alpha_path), Project("beta", beta_path)])
    client = TestClient(app, base_url="http://localhost")

    chosen = client.get("/api/identity", params={"project": "beta"})
    assert chosen.status_code == 200
    assert chosen.json()["name"] == "beta"
    assert chosen.json()["project_id"] == "github.com/snodo-dev/beta"

    everything = client.get("/api/identity")
    assert everything.status_code == 200
    assert everything.json()["name"] == "alpha"

    unknown = client.get("/api/identity", params={"project": "missing"})
    assert unknown.status_code == 404
    assert unknown.json()["error"]


def _fake_web(tmp_path, monkeypatch, version="1.0"):
    root = tmp_path / "web"
    static = root / "static"
    static.mkdir(parents=True)
    (root / "routes_identity.py").write_text("program")
    (static / "index.html").write_text("page")
    monkeypatch.setattr(routes_identity, "_WEB_DIR", root)
    state = {"version": version}
    monkeypatch.setattr(routes_identity, "_installed_version", lambda: state["version"])
    return root, state


def _client(tmp_path, monkeypatch):
    project_path = tmp_path / "checkout"
    project_path.mkdir(exist_ok=True)
    monkeypatch.setattr(routes_identity.project, "resolve_project_id", lambda _path: ("local:id", "local"))
    app = create_app([Project("checkout", project_path)])
    return TestClient(app, base_url="http://localhost")


def test_restart_needed_is_false_right_after_start(tmp_path, monkeypatch):
    _fake_web(tmp_path, monkeypatch)
    response = _client(tmp_path, monkeypatch).get("/api/identity")
    assert response.status_code == 200
    assert response.json()["restart_needed"] is False


def test_restart_needed_is_true_after_a_changed_file(tmp_path, monkeypatch):
    root, _state = _fake_web(tmp_path, monkeypatch)
    project_path = tmp_path / "checkout"
    project_path.mkdir()
    app = create_app([Project("checkout", project_path)])
    (root / "routes_identity.py").write_text("program changed")
    response = TestClient(app, base_url="http://localhost").get("/api/identity")
    assert response.json()["restart_needed"] is True


def test_restart_needed_is_true_when_a_file_is_removed(tmp_path, monkeypatch):
    root, _state = _fake_web(tmp_path, monkeypatch)
    project_path = tmp_path / "checkout"
    project_path.mkdir()
    app = create_app([Project("checkout", project_path)])
    (root / "static" / "index.html").unlink()
    response = TestClient(app, base_url="http://localhost").get("/api/identity")
    assert response.json()["restart_needed"] is True


def test_restart_needed_is_true_after_another_version(tmp_path, monkeypatch):
    _root, state = _fake_web(tmp_path, monkeypatch)
    client = _client(tmp_path, monkeypatch)
    state["version"] = "2.0"
    response = client.get("/api/identity")
    assert response.json()["restart_needed"] is True


def test_restart_needed_is_false_when_files_cannot_be_read(tmp_path, monkeypatch):
    _fake_web(tmp_path, monkeypatch)

    def fail(_root):
        raise OSError("cannot read")

    monkeypatch.setattr(routes_identity, "_snapshot", fail)
    response = _client(tmp_path, monkeypatch).get("/api/identity")
    assert response.status_code == 200
    assert response.json()["restart_needed"] is False


def test_restart_needed_is_false_when_a_later_read_fails(tmp_path, monkeypatch):
    _fake_web(tmp_path, monkeypatch)
    client = _client(tmp_path, monkeypatch)

    def fail(_root):
        raise OSError("cannot read")

    monkeypatch.setattr(routes_identity, "_snapshot", fail)
    response = client.get("/api/identity")
    assert response.status_code == 200
    assert response.json()["restart_needed"] is False


def test_second_request_within_ten_seconds_reads_no_file(tmp_path, monkeypatch):
    _fake_web(tmp_path, monkeypatch)
    clock = {"now": 100.0}
    monkeypatch.setattr(routes_identity, "_monotonic", lambda: clock["now"])
    original = routes_identity._snapshot
    calls = []

    def counting(root):
        calls.append(root)
        return original(root)

    monkeypatch.setattr(routes_identity, "_snapshot", counting)
    client = _client(tmp_path, monkeypatch)
    calls.clear()

    assert client.get("/api/identity").json()["restart_needed"] is False
    assert len(calls) == 1

    (routes_identity._WEB_DIR / "static" / "index.html").write_text("changed")
    clock["now"] = 105.0
    assert client.get("/api/identity").json()["restart_needed"] is False
    assert len(calls) == 1

    clock["now"] = 111.0
    assert client.get("/api/identity").json()["restart_needed"] is True
    assert len(calls) == 2
