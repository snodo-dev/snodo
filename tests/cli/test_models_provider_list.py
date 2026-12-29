"""Tests for ``snodo models --provider-list``.

FILE: tests/cli/test_models_provider_list.py
"""

import json
import socket
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from snodo.cli.commands.models_cmd import register
from snodo.cli.commands.models_providers import models_provider_list_command
from snodo.config import DEFAULT_PROVIDER_CATALOG, ConfigManager


_PROVIDER_ENV_VARS = [
    provider.api_key_env
    for provider in DEFAULT_PROVIDER_CATALOG.values()
    if provider.api_key_env
] + [
    "ENVSET_KEY",
    "ENVREF_KEY",
    "ENVUNSET_KEY",
    "MISSING_VAR",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
]


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    snodo_home = tmp_path / "snodo"
    home.mkdir()
    snodo_home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SNODO_HOME", str(snodo_home))
    for name in _PROVIDER_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    from snodo import config as config_module

    config_module._config_cache.clear()
    yield tmp_path


def _write_config(tmp_path, config):
    ConfigManager(config_dir=tmp_path / "snodo").save(config)


def _run_list(capsys, *, json_mode=False):
    result = models_provider_list_command(SimpleNamespace(json=json_mode))
    captured = capsys.readouterr()
    return result, captured.out, captured.err


def test_provider_list_shows_every_key_source_roles_and_no_secrets(
    tmp_path, monkeypatch, capsys
):
    _write_config(
        tmp_path,
        {
            "model": "openai/gpt-4o",
            "providers": {
                "openai": {"api_key": "sk-literal-secret"},
                "anthropic": {"api_key": "@keys/anthropic.key"},
                "envset": {"api_key_env": "ENVSET_KEY"},
                "envunset": {"api_key_env": "ENVUNSET_KEY"},
                "envref": {"api_key_ref": "env:ENVREF_KEY"},
                "commandprov": {
                    "api_key_ref": "command:secret-tool --token command-secret-arg"
                },
                "chatgpt": {"auth": "chatgpt-oauth"},
                "ollama": {
                    "base_url": "http://localhost:11434/v1",
                    "litellm_provider": "openai",
                },
            },
            "llm": {
                "coder": {"model": "openai/gpt-4o"},
                "validator": {"model": "anthropic/claude"},
                "classifier": {"model": "envset/classifier-model"},
                "recon": {"models": ["ollama/qwen"]},
            },
        },
    )
    key_path = tmp_path / "home" / ".ssh" / "NO-AGENT" / "keys" / "anthropic.key"
    key_path.parent.mkdir(parents=True)
    key_path.write_bytes(b"encrypted-secret-bytes")
    monkeypatch.setenv("ENVSET_KEY", "env-secret-value")
    monkeypatch.setenv("ENVREF_KEY", "envref-secret-value")
    monkeypatch.setattr(
        "snodo.infrastructure.chatgpt_oauth.chatgpt_sign_in_state",
        lambda: {"signed_in": True},
    )
    monkeypatch.setattr(
        "snodo.config.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("provider-list must not run a command")
        ),
    )
    monkeypatch.setattr(
        ConfigManager,
        "_resolve_key_reference",
        staticmethod(
            lambda reference: (_ for _ in ()).throw(
                AssertionError("provider-list must not resolve a reference")
            )
        ),
    )

    class NoSocket:
        def __init__(self, *args, **kwargs):
            raise AssertionError("provider-list must not send a request")

    monkeypatch.setattr(socket, "socket", NoSocket)

    result, out, err = _run_list(capsys)

    assert result == 0
    assert err == ""
    lines = {line.split()[0]: line for line in out.splitlines() if line.startswith("  ")}

    assert "in config file" in lines["openai"]
    assert "roles: coder" in lines["openai"]

    assert "encrypted key file" in lines["anthropic"]
    assert "roles: validator" in lines["anthropic"]

    assert "environment variable ENVSET_KEY" in lines["envset"]
    assert "roles: classifier" in lines["envset"]

    assert "no key (ENVUNSET_KEY not set)" in lines["envunset"]
    assert "roles: none" in lines["envunset"]

    assert "environment variable ENVREF_KEY" in lines["envref"]
    assert "roles: none" in lines["envref"]

    assert "command" in lines["commandprov"]
    assert "roles: none" in lines["commandprov"]

    assert "sign-in (signed in)" in lines["chatgpt"]
    assert "roles: none" in lines["chatgpt"]

    assert "no key needed" in lines["ollama"]
    assert "roles: recon" in lines["ollama"]

    for secret in (
        "sk-literal-secret",
        "encrypted-secret-bytes",
        "env-secret-value",
        "envref-secret-value",
        "secret-tool",
        "command-secret-arg",
    ):
        assert secret not in out
        assert secret not in err


def test_provider_list_keeps_configured_missing_key_and_omits_known_unconfigured(
    tmp_path, capsys
):
    _write_config(
        tmp_path,
        {
            "providers": {
                "missingenv": {"api_key_env": "MISSING_VAR"},
                "bare": {"probe_model": "model"},
            }
        },
    )

    result, out, err = _run_list(capsys)

    assert result == 0
    assert err == ""
    lines = {line.split()[0]: line for line in out.splitlines() if line.startswith("  ")}
    assert "no key (MISSING_VAR not set)" in lines["missingenv"]
    assert "no key" in lines["bare"]
    for known in ("openai", "anthropic", "openrouter", "google", "snodo-cloud"):
        assert known not in lines


def test_provider_list_empty_config(tmp_path, capsys):
    _write_config(tmp_path, {})

    result, out, err = _run_list(capsys)

    assert result == 0
    assert err == ""
    assert "No providers configured." in out
    for known in ("openai", "anthropic", "snodo-cloud"):
        assert known not in out

    result, out, _ = _run_list(capsys, json_mode=True)
    payload = json.loads(out)
    assert result == 0
    assert payload == {
        "schema": "snodo.models-provider-list.v1",
        "ok": True,
        "providers": [],
    }


def test_provider_list_json_is_the_same_data_without_secrets(
    tmp_path, monkeypatch, capsys
):
    _write_config(
        tmp_path,
        {
            "model": "openai/gpt-4o",
            "providers": {
                "openai": {"api_key": "sk-json-secret"},
                "envunset": {"api_key_env": "ENVUNSET_KEY"},
            },
            "llm": {"coder": {"model": "openai/gpt-4o"}},
        },
    )
    monkeypatch.setenv("ENVUNSET_KEY", "")

    result, out, err = _run_list(capsys, json_mode=True)
    payload = json.loads(out)

    assert result == 0
    assert err == ""
    assert payload["schema"] == "snodo.models-provider-list.v1"
    assert payload["ok"] is True
    assert set(payload) == {"schema", "ok", "providers"}
    by_name = {entry["name"]: entry for entry in payload["providers"]}
    assert set(by_name) == {"openai", "envunset"}
    for entry in payload["providers"]:
        assert set(entry) == {
            "name",
            "source",
            "env_var",
            "key_available",
            "roles",
        }
    assert by_name["openai"] == {
        "name": "openai",
        "source": "config_file",
        "env_var": None,
        "key_available": True,
        "roles": ["coder", "validator", "classifier", "recon"],
    }
    assert by_name["envunset"]["source"] == "no_key"
    assert by_name["envunset"]["env_var"] == "ENVUNSET_KEY"
    assert by_name["envunset"]["key_available"] is False
    assert "sk-json-secret" not in out


def test_cli_accepts_provider_list_and_default_listing_names_it(
    tmp_path, monkeypatch, capsys
):
    _write_config(
        tmp_path,
        {"providers": {"openai": {"api_key": "sk-cli-secret"}}},
    )
    app = typer.Typer()
    register(app)
    runner = CliRunner()

    listed = runner.invoke(app, ["models", "--provider-list"])
    assert listed.exit_code == 0
    assert "openai" in listed.output
    assert "in config file" in listed.output
    assert "sk-cli-secret" not in listed.output

    default = runner.invoke(app, ["models"])
    assert default.exit_code == 0
    last_line = [line for line in default.output.splitlines() if line.strip()][-1]
    assert "--provider-list" in last_line
    assert "sk-cli-secret" not in default.output
