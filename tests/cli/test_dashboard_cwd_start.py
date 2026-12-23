from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from snodo.cli.commands import dashboard_cmd


def make_app():
    app = typer.Typer()
    dashboard_cmd.register(app)
    return app


@pytest.mark.parametrize("inside_project", [True, False])
def test_dashboard_prefers_cwd_and_falls_back_to_environment(monkeypatch, tmp_path, inside_project):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SNODO_HOME", str(home / ".snodo"))

    project_a = tmp_path / "project_a"
    project_b = tmp_path / "project_b"
    for project in (project_a, project_b):
        (project / ".snodo").mkdir(parents=True)
    inside = project_a / "nested"
    outside = tmp_path / "outside"
    inside.mkdir()
    outside.mkdir()
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(project_b))
    monkeypatch.chdir(inside if inside_project else outside)
    expected = str((project_a if inside_project else project_b).resolve())

    snapshots = []
    dashboards = []
    monkeypatch.setattr("snodo.dashboard.snapshot.build_snapshot", lambda root: snapshots.append(root) or {})
    monkeypatch.setattr("snodo.dashboard.app.run_dashboard", lambda **kwargs: dashboards.append(kwargs))

    result = CliRunner().invoke(make_app(), ["--json"])
    assert result.exit_code == 0, result.output
    assert snapshots == [expected]

    assert dashboard_cmd.dashboard_command(SimpleNamespace()) == 0
    assert dashboards == [{"project_root": expected}]
