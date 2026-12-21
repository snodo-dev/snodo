"""Cloud discovery previews and confirmation are safe before any writes."""

import json

import pytest
import yaml
from typer.testing import CliRunner

from snodo.cli.commands import cloud_discover_cmd as discover
from snodo.cli.commands.cloud_cmd import app
from snodo.infrastructure.cloud_discovery_client import CloudDiscoveryError


@pytest.fixture
def setup_cloud(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path = tmp_path / "config.yml"
    path.write_text(yaml.safe_dump({"cloud": {
        "api_url": "https://old.example", "models_url": "https://old.example/models",
        "tunnel_api_url": "https://old.example/tunnel", "api_key": "secret-key",
    }}))
    (tmp_path / "cloud_oauth.json").write_text(json.dumps({"access_token": "secret-token"}))
    (tmp_path / "cloud_sync.json").write_text(json.dumps({"s": {"refused": True, "last_synced_sequence": 3}}))
    from snodo.infrastructure import serve_registry
    monkeypatch.setattr(serve_registry, "list_serve_processes", lambda: [])
    return path


def full_document():
    return {"schema_version": 1, "edition": "enterprise", "version": "2.0",
            **{key: f"https://new.example/{key}" for key in (
                "base_url", "lease_url", "liveness_url", "models_url", "tunnel_api_url", "oauth_metadata_url")}}


def test_confirm_full_document(setup_cloud, monkeypatch, capsys):
    doc = full_document()
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: doc)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    assert discover.cloud_discover_command("https://cloud.example") == 0
    cloud = yaml.safe_load(setup_cloud.read_text())["cloud"]
    assert all(cloud[k] == v for k, v in doc.items() if k.endswith("_url"))
    assert "api_url" not in cloud and cloud["api_key"] == "secret-key"
    assert not (setup_cloud.parent / "cloud_oauth.json").exists()
    assert not json.loads((setup_cloud.parent / "cloud_sync.json").read_text())["s"]["refused"]
    out = capsys.readouterr().out
    assert "Edition: enterprise" in out and "Version: 2.0" in out
    assert all(doc[key] in out for key in doc if key.endswith("_url"))
    assert "sign-in and recorded sync refusals will be cleared" in out
    assert "snodo cloud login" in out and "secret" not in out


def test_partial_yes_replaces(setup_cloud, monkeypatch, capsys):
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: {"schema_version": 1})
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected prompt"))
    assert discover.cloud_discover_command("https://cloud.example/", yes=True) == 0
    cloud = yaml.safe_load(setup_cloud.read_text())["cloud"]
    assert cloud["base_url"] == "https://cloud.example"
    assert not {"api_url", "models_url", "tunnel_api_url"} & cloud.keys()
    assert "models: not offered by this cloud" in capsys.readouterr().out


@pytest.mark.parametrize("answer", ["n", "", "no"])
def test_decline_does_not_write(setup_cloud, monkeypatch, answer):
    before = {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()}
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: full_document())
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    assert discover.cloud_discover_command("https://cloud.example") == 1
    assert {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()} == before


def test_dry_run_and_noninteractive(setup_cloud, monkeypatch, capsys):
    before = {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()}
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: full_document())
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected prompt"))
    assert discover.cloud_discover_command("https://cloud.example", dry_run=True) == 0
    assert discover.cloud_discover_command("https://cloud.example") == 1
    assert "confirmation is needed" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()} == before


@pytest.mark.parametrize("doc, message", [
    ({}, "missing schema_version"), ({"schema_version": 2}, "schema 1"),
    ({"schema_version": 1, "min_client_version": "999999.0"}, "requires snodo"),
    ({"schema_version": 1, "models_url": "http://bad.example"}, "models_url"),
    ({"schema_version": 1, "models_url": "https://user:secret@bad.example"}, "models_url"),
])
def test_errors_do_not_write(setup_cloud, monkeypatch, capsys, doc, message):
    before = {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()}
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: doc)
    monkeypatch.setattr(discover, "__version__", "1.0")
    assert discover.cloud_discover_command("https://cloud.example", yes=True) == 1
    output = capsys.readouterr()
    assert len(output.err.splitlines()) == 1 and message in output.err
    assert not output.out and "secret" not in output.err
    assert {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()} == before


def test_fetch_error_and_invalid_input(setup_cloud, monkeypatch, capsys):
    def fail(url):
        raise CloudDiscoveryError("Discovery document not found")
    monkeypatch.setattr(discover, "fetch_cloud_discovery", fail)
    before = setup_cloud.read_bytes()
    assert discover.cloud_discover_command("https://cloud.example", yes=True) == 1
    assert capsys.readouterr().err.strip() == "Error: Discovery document not found"
    assert discover.cloud_discover_command("http://bad.example", yes=True) == 1
    assert "HTTPS" in capsys.readouterr().err
    assert setup_cloud.read_bytes() == before


def test_cli_returns_failure_and_registers_flags(setup_cloud, monkeypatch):
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: {})
    result = CliRunner().invoke(app, ["discover", "https://cloud.example", "--yes"])
    assert result.exit_code == 1 and "missing schema_version" in result.output
    result = CliRunner().invoke(app, ["discover", "--help"])
    assert result.exit_code == 0 and "--dry-run" in result.output and "--yes" in result.output
