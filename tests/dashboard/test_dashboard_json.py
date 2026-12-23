import json

import typer
from typer.testing import CliRunner

from snodo.cli.commands import dashboard_cmd


def make_app():
    app = typer.Typer()
    dashboard_cmd.register(app)
    return app


def test_json_prints_versioned_snapshot_without_starting_interface(monkeypatch, tmp_path):
    (tmp_path / ".snodo").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dashboard_cmd, "resolve_project_root", lambda start=None: str(tmp_path))
    result = CliRunner().invoke(make_app(), ["--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["schema"] == "snodo.dashboard.v1"
    assert payload["project"] == tmp_path.name
    assert {"header", "tiles", "in_flight", "waiting", "outcomes", "plans", "history", "notes"} <= payload.keys()


def test_json_rejects_web_and_web_options(tmp_path):
    runner = CliRunner()
    for args in (["--json", "--web"], ["--json", "--port", "1234"], ["--json", "--root", str(tmp_path)], ["--json", "--projects", str(tmp_path)]):
        result = runner.invoke(make_app(), args)
        assert result.exit_code != 0
        assert "--json cannot be combined" in result.output
