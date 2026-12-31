import typer
from starlette.routing import Route
from starlette.testclient import TestClient
from typer.testing import CliRunner

from snodo.cli.commands import dashboard_cmd
from snodo.web.app import create_app
from snodo.web.projects import add_project


def _cli_app() -> typer.Typer:
    app = typer.Typer()
    dashboard_cmd.register(app)
    return app


def test_every_read_route_answers_below_500_without_projects():
    app = create_app([])
    with TestClient(app, base_url="http://localhost") as client:
        routes = [
            route for route in app.routes
            if isinstance(route, Route)
            and "GET" in route.methods
            and not route.path.startswith("/api/chat/")
        ]
        assert routes
        for route in routes:
            response = client.get(route.path)
            assert response.status_code < 500, (route.path, response.status_code, response.text)


def test_cli_web_without_projects_starts_empty(monkeypatch):
    called = {}
    monkeypatch.setattr("snodo.web.roots.load_roots", lambda: [])
    monkeypatch.setattr("snodo.web.projects.resolve_projects", lambda roots, cwd: [])
    monkeypatch.setattr(
        "snodo.web.app.serve",
        lambda projects, port: called.update(projects=projects, port=port),
    )
    result = CliRunner().invoke(_cli_app(), ["--web"])
    assert result.exit_code == 0, result.output
    assert called["projects"] == []


def test_cli_web_with_empty_root_keeps_error_and_exit_code(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr("snodo.web.roots.save_roots", lambda roots: None)
    monkeypatch.setattr("snodo.web.projects.resolve_projects", lambda roots, cwd: [])
    monkeypatch.setattr("snodo.web.app.serve", lambda projects, port: called.append(projects))
    result = CliRunner().invoke(_cli_app(), ["--web", "--root", str(tmp_path)])
    assert result.exit_code == 1
    assert (
        "Error: No Snodo projects found; pass --root or run this command inside a snodo project."
        in result.output
    )
    assert called == []


def test_added_project_appears_once_in_projects_and_now(tmp_path):
    project_path = tmp_path / "later"
    (project_path / ".snodo").mkdir(parents=True)
    app = create_app([])
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/projects").json() == []

        add_project(app, project_path)
        add_project(app, str(project_path))
        add_project(app, project_path / ".." / project_path.name)

        expected = [{"name": "later", "path": str(project_path.resolve()), "current": False}]
        assert client.get("/api/projects").json() == expected
        now_projects = client.get("/api/now").json()["projects"]
        assert [row["name"] for row in now_projects] == ["later"]
