import json

from typer.testing import CliRunner

from snodo.cli.commands import integrations_cmd


def _overview(monkeypatch, targets=(), plugins=(), problems=()):
    from snodo.mcp import integrations_overview as module
    value = {
        "categories": [{"name": "trackers", "operations": [{"name": "sync", "intended_use": "Synchronize"}]}],
        "plugins": list(plugins), "targets": list(targets), "problems": list(problems),
    }
    monkeypatch.setattr(module, "integrations_overview", lambda _root: value)
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: ".")
    return value


def test_list_without_targets(monkeypatch):
    _overview(monkeypatch)
    result = CliRunner().invoke(integrations_cmd.app, ["list"])
    assert result.exit_code == 0
    assert "(none)" in result.stdout
    assert "sync" in result.stdout


def test_list_target_with_installed_plugin(monkeypatch):
    _overview(monkeypatch, [{"plugin": "github", "name": "main", "enabled": True}], [{"name": "github", "status": "installed", "operations": ["sync"]}])
    result = CliRunner().invoke(integrations_cmd.app, ["list"])
    assert result.exit_code == 0
    assert "main (github)" in result.stdout
    assert "github: installed (sync)" in result.stdout
    assert "Warning" not in result.stdout


def test_list_flags_missing_plugin(monkeypatch):
    _overview(monkeypatch, [{"plugin": "gone", "name": "main", "enabled": True}], problems=[{"type": "missing_plugin", "plugin": "gone", "target": "main"}])
    result = CliRunner().invoke(integrations_cmd.app, ["list"])
    assert result.exit_code == 0
    assert "missing plugin" in result.stdout


def test_list_json_schema_and_settings_values_not_exposed(monkeypatch):
    value = _overview(monkeypatch, [{"plugin": "github", "name": "main", "enabled": True, "settings_keys": ["token"]}])
    result = CliRunner().invoke(integrations_cmd.app, ["list", "--json"])
    payload = json.loads(result.stdout)
    assert result.exit_code == 0
    assert payload["schema"] == "snodo.integrations.v1"
    assert payload["ok"] is True
    assert payload["categories"] == value["categories"]
    assert payload["plugins"] == value["plugins"]
    assert payload["targets"] == value["targets"]
    assert payload["problems"] == value["problems"]
    assert "secret" not in result.stdout


def test_json_outside_project_has_error_payload(monkeypatch):
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: None)
    result = CliRunner().invoke(integrations_cmd.app, ["list", "--json"])
    payload = json.loads(result.stdout)
    assert result.exit_code == 0
    assert payload == {
        "schema": "snodo.integrations.v1",
        "ok": False,
        "error": "Not inside a Snodo project",
    }
