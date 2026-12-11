import json

from typer.testing import CliRunner

from snodo.cli.commands import plugins_cmd


def _fakes(monkeypatch):
    import snodo.mcp.plugin_status as status
    import snodo.tools.plugin_catalogue as catalogue
    from types import SimpleNamespace

    monkeypatch.setattr(status, "extension_plugin_status", lambda: {
        "snodo.providers": {"github": {"status": "installed"}, "broken": {"status": "failed", "error": "bad import"}},
        "snodo.validators": {},
    })
    monkeypatch.setattr(catalogue, "list_plugins", lambda: (
        SimpleNamespace(name="github", distribution="snodo-provider-github", entry_point_group="snodo.providers", description="GitHub provider", bundled=True),
        SimpleNamespace(name="gitlab", distribution="snodo-provider-gitlab", entry_point_group="snodo.providers", description="GitLab provider", bundled=False),
    ))


def test_list_human_shows_status_failure_and_optional_catalogue(monkeypatch):
    _fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["list"])
    assert result.exit_code == 0
    assert "github: installed" in result.stdout
    assert "broken: failed: bad import" in result.stdout
    assert "Not installed:" in result.stdout
    assert "snodo plugins install gitlab" in result.stdout


def test_list_json_schema_and_fields(monkeypatch):
    _fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["list", "--json"])
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.plugins.v1"
    assert payload["groups"]["snodo.providers"][0]["error"] == "bad import"
    assert payload["not_installed"][0]["name"] == "gitlab"


def test_list_group_filters(monkeypatch):
    _fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["list", "--group", "snodo.providers", "--json"])
    payload = json.loads(result.stdout)
    assert list(payload["groups"]) == ["snodo.providers"]
    assert [item["name"] for item in payload["not_installed"]] == ["gitlab"]
