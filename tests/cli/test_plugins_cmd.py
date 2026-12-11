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
        "snodo.trackers": {"jira": {"status": "installed"}, "broken-tracker": {"status": "failed", "error": "tracker import failed"}},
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
    assert "snodo.trackers:" in result.stdout
    assert "jira: installed" in result.stdout
    assert "broken-tracker: failed: tracker import failed" in result.stdout
    assert "Not installed:" in result.stdout
    assert "snodo plugins install gitlab" in result.stdout


def test_list_json_schema_and_fields(monkeypatch):
    _fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["list", "--json"])
    payload = json.loads(result.stdout)
    assert payload["schema"] == "snodo.plugins.v1"
    assert payload["groups"]["snodo.providers"][0]["error"] == "bad import"
    assert [item["name"] for item in payload["groups"]["snodo.trackers"]] == ["broken-tracker", "jira"]
    assert payload["groups"]["snodo.trackers"][0]["error"] == "tracker import failed"
    assert payload["not_installed"][0]["name"] == "gitlab"


def test_list_tracker_group_filter(monkeypatch):
    _fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["list", "--group", "snodo.trackers", "--json"])
    payload = json.loads(result.stdout)
    assert list(payload["groups"]) == ["snodo.trackers"]
    assert [item["name"] for item in payload["groups"]["snodo.trackers"]] == ["broken-tracker", "jira"]


def test_list_group_filters(monkeypatch):
    _fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["list", "--group", "snodo.providers", "--json"])
    payload = json.loads(result.stdout)
    assert list(payload["groups"]) == ["snodo.providers"]
    assert [item["name"] for item in payload["not_installed"]] == ["gitlab"]


def _install_fakes(monkeypatch, *, exit_code=0, output=""):
    from types import SimpleNamespace
    import snodo.tools.plugin_catalogue as catalogue
    import snodo.tools.plugin_installer as installer
    import snodo.mcp.plugin_status as status

    plugins = (
        SimpleNamespace(name="gitlab", distribution="snodo-provider-gitlab", entry_point_group="snodo.providers", description="GitLab", bundled=False),
        SimpleNamespace(name="github", distribution="snodo-provider-github", entry_point_group="snodo.providers", description="GitHub", bundled=True),
    )
    monkeypatch.setattr(catalogue, "list_plugins", lambda: plugins)
    monkeypatch.setattr(catalogue, "get_plugin", lambda name: next((p for p in plugins if p.name == name), None))
    monkeypatch.setattr(catalogue, "get_plugin_by_distribution", lambda name: next((p for p in plugins if p.distribution == name), None))
    monkeypatch.setattr(installer, "detect_install_environment", lambda: SimpleNamespace(kind="virtualenv", interpreter="/python"))
    calls = []
    def runner(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=exit_code, stdout=output, stderr="")
    monkeypatch.setattr(plugins_cmd, "_runner", runner)
    monkeypatch.setattr(status, "extension_plugin_status", lambda: {"snodo.providers": {"gitlab": {"status": "installed"}}})
    return calls


def test_catalogued_install(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["install", "gitlab"])
    assert result.exit_code == 0
    assert "gitlab installed and loaded" in result.stdout
    assert calls[0][-1] == "snodo-provider-gitlab==" + __import__("importlib.metadata").metadata.version("snodo")


def test_bundled_plugin(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["install", "github"])
    assert result.exit_code == 0 and "already included" in result.stdout
    assert not calls


def test_package_confirmation_declined(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["install", "--package", "third-party-pkg"], input="n\n")
    assert result.exit_code != 0 and "third-party code" in result.stdout
    assert not calls


def test_package_confirmation_accepted(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["install", "--package", "third-party-pkg"], input="y\n")
    assert result.exit_code == 0
    assert calls[0][-1] == "third-party-pkg"


def test_package_yes_skips_confirmation(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["install", "--package", "third-party-pkg", "--yes"])
    assert result.exit_code == 0 and len(calls) == 1


def test_dry_run_does_not_install(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["install", "gitlab", "--dry-run"])
    assert result.exit_code == 0 and "Command:" in result.stdout
    assert not calls


def test_hostile_package_name_refused(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["install", "--package", "bad;touch /tmp/pwn", "--yes"])
    assert result.exit_code != 0
    assert not calls


def test_uninstall_catalogued_plugin(monkeypatch):
    calls = _install_fakes(monkeypatch)
    result = CliRunner().invoke(plugins_cmd.app, ["uninstall", "gitlab"])
    assert result.exit_code == 0 and "Uninstalled gitlab" in result.stdout
    assert "uninstall" in calls[0]


def test_failed_install_reports_output(monkeypatch):
    calls = _install_fakes(monkeypatch, exit_code=7, output="pip failed")
    result = CliRunner().invoke(plugins_cmd.app, ["install", "gitlab"])
    assert result.exit_code == 7
    assert "pip failed" in result.output
    assert "Command:" in result.output
    assert len(calls) == 1
