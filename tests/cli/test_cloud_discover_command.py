"""Cloud discovery previews and confirmation are safe before any writes."""

import json
import re

import pytest
import yaml
from typer.testing import CliRunner

from snodo.cli.commands import cloud_discover_cmd as discover
from snodo.cli.commands import cloud_cmd
from snodo.cli.commands.cloud_cmd import app
from snodo.infrastructure.cloud_discovery_client import CloudDiscoveryError


@pytest.fixture
def setup_cloud(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    monkeypatch.setattr(cloud_cmd, "cloud_login_command", lambda *, no_browser: pytest.fail("unexpected sign-in"))
    path = tmp_path / "config.yml"
    path.write_text(yaml.safe_dump({"cloud": {
        "api_url": "https://old.example", "models_url": "https://old.example/models",
        "tunnel_api_url": "https://old.example/tunnel",
        "config_api_url": "https://old.example/v1/config", "api_key": "secret-key",
    }}))
    (tmp_path / "cloud_oauth.json").write_text(json.dumps({"access_token": "secret-token"}))
    (tmp_path / "cloud_sync.json").write_text(json.dumps({"s": {"refused": True, "last_synced_sequence": 3}}))
    from snodo.infrastructure import serve_registry
    monkeypatch.setattr(serve_registry, "list_serve_processes", lambda: [])
    return path


def full_document():
    return {"schema_version": 1, "edition": "enterprise", "version": "2.0",
            **{key: f"https://new.example/{key}" for key in (
                "base_url", "lease_url", "liveness_url", "models_url", "tunnel_api_url",
                "oauth_metadata_url", "config_api_url")}}


def test_confirm_full_document(setup_cloud, monkeypatch, capsys):
    doc = full_document()
    calls = []
    monkeypatch.setattr(cloud_cmd, "cloud_login_command", lambda *, no_browser: calls.append(no_browser) or 0)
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
    assert calls == [False]
    assert "snodo cloud login" not in out and "secret" not in out


def test_partial_yes_replaces(setup_cloud, monkeypatch, capsys):
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: {"schema_version": 1})
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected prompt"))
    assert discover.cloud_discover_command("https://cloud.example/", yes=True) == 0
    cloud = yaml.safe_load(setup_cloud.read_text())["cloud"]
    assert cloud["base_url"] == "https://cloud.example"
    assert not {"api_url", "models_url", "tunnel_api_url", "config_api_url"} & cloud.keys()
    out = capsys.readouterr().out
    assert "models: not offered by this cloud" in out
    assert "config: not offered by this cloud" in out
    assert "Sign-in is not available" in out and "snodo cloud connect <key>" in out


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
    help_text = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert result.exit_code == 0 and "--dry-run" in help_text and "--yes" in help_text and "--no-browser" in help_text


@pytest.mark.parametrize("no_browser", [False, True])
def test_login_after_store(setup_cloud, monkeypatch, no_browser):
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: full_document())
    calls = []
    def login(*, no_browser):
        assert yaml.safe_load(setup_cloud.read_text())["cloud"]["base_url"] == full_document()["base_url"]
        calls.append(no_browser)
        return 0
    monkeypatch.setattr(cloud_cmd, "cloud_login_command", login)
    args = ["discover", "https://cloud.example", "--yes"]
    if no_browser:
        args.append("--no-browser")
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0
    assert calls == [no_browser]
    assert "snodo cloud login" not in result.output


def test_failed_login_preserves_settings(setup_cloud, monkeypatch, capsys):
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: full_document())
    monkeypatch.setattr(cloud_cmd, "cloud_login_command", lambda *, no_browser: 1)
    assert discover.cloud_discover_command("https://cloud.example", yes=True) == 1
    assert yaml.safe_load(setup_cloud.read_text())["cloud"]["base_url"] == full_document()["base_url"]
    assert "settings were stored" in capsys.readouterr().err


def test_unchanged_signed_in_skips_login(setup_cloud, monkeypatch, capsys):
    doc = full_document()
    setup_cloud.write_text(yaml.safe_dump({"cloud": {k: v for k, v in doc.items() if k.endswith("_url")}}))
    (setup_cloud.parent / "cloud_oauth.json").write_text(json.dumps({"access_token": "secret", "expires_at": 4102444800}))
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: doc)
    assert discover.cloud_discover_command("https://cloud.example", yes=True) == 0
    assert "Already signed in" in capsys.readouterr().out


def test_expired_sign_in_runs_login(setup_cloud, monkeypatch):
    doc = full_document()
    setup_cloud.write_text(yaml.safe_dump({"cloud": {k: v for k, v in doc.items() if k.endswith("_url")}}))
    (setup_cloud.parent / "cloud_oauth.json").write_text(json.dumps({"access_token": "secret", "expires_at": 1}))
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: doc)
    calls = []
    monkeypatch.setattr(cloud_cmd, "cloud_login_command", lambda *, no_browser: calls.append(no_browser) or 0)
    assert discover.cloud_discover_command("https://cloud.example", yes=True) == 0
    assert calls == [False]


@pytest.mark.parametrize("answer", ["", "y", "YeS"])
def test_default_cloud_then_apply_confirmation(setup_cloud, monkeypatch, answer):
    calls, prompts = [], []
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: calls.append(url) or {"schema_version": 1})
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    answers = iter([answer, "yes"])
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or next(answers))
    assert discover.cloud_discover_command() == 0
    assert calls == ["https://app.snodo.dev"]
    assert prompts == ["Do you want to use https://app.snodo.dev/ for discovery? [Y/n] ",
                       "Apply these settings? [y/N] "]
    assert yaml.safe_load(setup_cloud.read_text())["cloud"]["base_url"] == "https://app.snodo.dev"


@pytest.mark.parametrize("answer", ["no", "other", EOFError, KeyboardInterrupt])
def test_default_cloud_declined(setup_cloud, monkeypatch, capsys, answer):
    before = {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()}
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: pytest.fail("unexpected discovery"))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    def respond(prompt):
        if isinstance(answer, type):
            raise answer
        return answer
    monkeypatch.setattr("builtins.input", respond)
    assert discover.cloud_discover_command() == 1
    assert "snodo cloud discover <url>" in capsys.readouterr().err
    assert {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()} == before


@pytest.mark.parametrize("flag", ["--yes", "--dry-run"])
def test_default_cloud_cli_unattended(setup_cloud, monkeypatch, flag):
    calls = []
    before = {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()}
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: calls.append(url) or {"schema_version": 1})
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected prompt"))
    result = CliRunner().invoke(app, ["discover", flag])
    assert result.exit_code == 0, result.output
    assert calls == ["https://app.snodo.dev"]
    if flag == "--dry-run":
        assert {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()} == before


def test_default_cloud_noninteractive_fails_before_discovery(setup_cloud, monkeypatch):
    before = {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()}
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: pytest.fail("unexpected discovery"))
    result = CliRunner().invoke(app, ["discover"])
    assert result.exit_code != 0
    assert "give an address or use --yes for https://app.snodo.dev/" in result.output
    assert {p.name: p.read_bytes() for p in setup_cloud.parent.iterdir()} == before


def test_explicit_address_only_asks_apply(setup_cloud, monkeypatch):
    prompts = []
    monkeypatch.setattr(discover, "fetch_cloud_discovery", lambda url: {"schema_version": 1})
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "no")
    assert discover.cloud_discover_command("https://cloud.example") == 1
    assert prompts == ["Apply these settings? [y/N] "]
