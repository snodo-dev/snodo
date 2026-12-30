import re
from pathlib import Path
from types import SimpleNamespace

import typer
from typer.testing import CliRunner

from snodo.cli.commands import dashboard_cmd


runner = CliRunner()


def make_app():
    app = typer.Typer()
    dashboard_cmd.register(app)
    return app


def test_no_flags_and_cli_use_terminal_path(monkeypatch):
    calls = []
    monkeypatch.setattr(dashboard_cmd, "dashboard_command", lambda args: calls.append(args) or 0)
    app = make_app()

    assert runner.invoke(app, []).exit_code == 0
    assert runner.invoke(app, ["--cli"]).exit_code == 0
    assert calls == [SimpleNamespace(), SimpleNamespace()]


def test_web_root_saves_and_serves_projects(monkeypatch, tmp_path):
    project = object()
    called = {}
    monkeypatch.setattr("snodo.web.roots.save_roots", lambda roots: called.update(saved=roots))
    monkeypatch.setattr("snodo.web.projects.resolve_projects", lambda roots, cwd: [project])
    monkeypatch.setattr("snodo.web.app.serve", lambda projects, port: called.update(served=projects, port=port))

    result = runner.invoke(make_app(), ["--web", "--root", str(tmp_path), "--port", "8123"])
    assert result.exit_code == 0, result.output
    assert called["saved"] == [Path(tmp_path)]
    assert called["served"] == [project]
    assert called["port"] == 8123


def test_web_uses_saved_roots(monkeypatch):
    called = {}
    monkeypatch.setattr("snodo.web.roots.load_roots", lambda: ["/saved"])
    monkeypatch.setattr("snodo.web.projects.resolve_projects", lambda roots, cwd: called.update(roots=roots) or [object()])
    monkeypatch.setattr("snodo.web.app.serve", lambda projects, port: None)

    result = runner.invoke(make_app(), ["--web"])
    assert result.exit_code == 0, result.output
    assert called["roots"] == ["/saved"]


def test_web_without_projects_starts_empty(monkeypatch):
    called = {}
    monkeypatch.setattr("snodo.web.roots.load_roots", lambda: [])
    monkeypatch.setattr("snodo.web.projects.resolve_projects", lambda roots, cwd: [])
    monkeypatch.setattr("snodo.web.app.serve", lambda projects, port: called.update(projects=projects))
    result = runner.invoke(make_app(), ["--web"])
    assert result.exit_code == 0, result.output
    assert called["projects"] == []


def test_web_root_without_projects_fails_with_guidance(monkeypatch, tmp_path):
    monkeypatch.setattr("snodo.web.roots.save_roots", lambda roots: None)
    monkeypatch.setattr("snodo.web.projects.resolve_projects", lambda roots, cwd: [])
    result = runner.invoke(make_app(), ["--web", "--root", str(tmp_path)])
    assert result.exit_code == 1
    assert "pass --root or run this command inside a snodo project" in result.output


def test_cli_rejects_web_options(monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard_cmd, "dashboard_command", lambda args: 0)
    result = runner.invoke(make_app(), ["--cli", "--root", str(tmp_path)])
    assert result.exit_code != 0
    assert "only valid with --web" in result.output


def test_help_shows_mode_options():
    result = runner.invoke(make_app(), ["--help"])
    assert result.exit_code == 0
    # Typer forces colour under GITHUB_ACTIONS, which splits flags with escape codes.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--web" in plain
    assert "--cli" in plain


def test_help_describes_predictable_port_default():
    result = runner.invoke(make_app(), ["--help"])
    assert result.exit_code == 0
    assert "44331" in result.output


def test_web_projects_preserves_order_without_saving_roots(monkeypatch, tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    for path in (first, second):
        (path / ".snodo").mkdir(parents=True)
    called = {}
    monkeypatch.setattr("snodo.web.roots.save_roots", lambda roots: (_ for _ in ()).throw(AssertionError("saved roots")))
    monkeypatch.setattr("snodo.web.app.serve", lambda projects, port: called.update(projects=projects))
    result = runner.invoke(make_app(), ["--web", "--projects", f"{second},{first}"])
    assert result.exit_code == 0, result.output
    assert [project.path for project in called["projects"]] == [second, first]


def test_cli_projects_passes_roots_to_run_dashboard(monkeypatch, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    for path in (first, second):
        (path / ".snodo").mkdir(parents=True)
    called = []
    monkeypatch.setattr("snodo.dashboard.app.run_dashboard", lambda **kwargs: called.append(kwargs))
    result = runner.invoke(make_app(), ["--cli", "--projects", f"{second},{first}"])
    assert result.exit_code == 0, result.output
    assert called == [{"project_root": str(second), "project_roots": [str(second), str(first)]}]


def test_projects_bad_entry_exits_with_resolver_message(tmp_path):
    result = runner.invoke(make_app(), ["--projects", str(tmp_path / "missing")])
    assert result.exit_code == 1
    assert f"Error: Project entry '{tmp_path / 'missing'}'" in result.output


def test_projects_rejects_root(tmp_path):
    result = runner.invoke(make_app(), ["--projects", str(tmp_path), "--root", str(tmp_path)])
    assert result.exit_code == 1
    assert "--projects cannot be combined with --root" in result.output


def test_projects_tilde_expanded_after_equals(monkeypatch, tmp_path):
    home = tmp_path / "home"
    project = home / "project"
    (project / ".snodo").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    called = []
    monkeypatch.setattr("snodo.web.app.serve", lambda projects, port: called.extend(projects))
    result = runner.invoke(make_app(), ["--web", "--projects=~/project"])
    assert result.exit_code == 0, result.output
    assert called[0].path == project


def test_help_explains_project_selection_and_examples():
    result = runner.invoke(make_app(), ["--help"])
    assert result.exit_code == 0
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--projects" in plain
    assert "press p" in plain
    assert "Examples:" in plain
    assert "snodo dashboard --web --port 8123" in plain
