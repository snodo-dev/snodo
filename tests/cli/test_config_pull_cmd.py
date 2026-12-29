"""Tests for `snodo config pull`."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from snodo import config_pull
from snodo.cli.commands import config_pull_cmd
from snodo.cli.main import main
from snodo.infrastructure.cloud_config_client import SharedConfig


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "snodo"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    path = home / "config.yml"
    monkeypatch.setattr(config_pull_cmd, "resolve_cloud_credential", lambda config: ("oauth-token", True))
    return home, path


def _write(path: Path, data) -> str:
    if isinstance(data, str):
        text = data
    else:
        text = yaml.safe_dump(data, sort_keys=False)
    path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)
    return text


def _install_fetch(monkeypatch, document, name="default"):
    calls: list[tuple[str, str, str | None]] = []

    def fake(address, token, name=None):
        calls.append((address, token, name))
        return SharedConfig(
            name=name or "default",
            is_default=name is None,
            updated_at="",
            document=document,
        )

    monkeypatch.setattr(config_pull_cmd, "fetch_shared_config", fake)
    return calls


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.name}.before-pull-*"))


def _output(capsys) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


def _interactive(monkeypatch, answer):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)


def test_default_pull_keeps_local_settings_and_creates_kept_backup(config_home, monkeypatch, capsys):
    home, path = config_home
    current = {
        "model": "local-model",
        "providers": {"old": {"base_url": "https://old.invalid"}},
        "cloud": {"api_key": "local-cloud-key", "config_api_url": "https://config.invalid"},
        "integrations_file": "local-integrations.yml",
    }
    original = _write(path, current)
    document = {
        "model": "shared-model",
        "providers": {
            "shared": {"api_key_env": "SNODO_TEST_MISSING_KEY"},
            "changed": {"base_url": "https://new.invalid"},
        },
        "cloud": {"api_key": "remote-key"},
    }
    calls = _install_fetch(monkeypatch, document)
    monkeypatch.delenv("SNODO_TEST_MISSING_KEY", raising=False)
    _interactive(monkeypatch, "yes")

    assert main(["config", "pull"]) == 0

    result = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert result["model"] == "shared-model"
    assert result["cloud"] == current["cloud"]
    assert result["integrations_file"] == "local-integrations.yml"
    assert result["providers"] == document["providers"]
    assert calls == [("https://config.invalid", "oauth-token", None)]

    backups = _backups(path)
    assert len(backups) == 1
    assert re.fullmatch(r"config\.yml\.before-pull-\d{8}T\d{6}Z(?:-\d+)?", backups[0].name)
    assert backups[0].read_text(encoding="utf-8") == original
    assert backups[0].stat().st_mode & 0o777 == 0o600
    assert path.stat().st_mode & 0o777 == 0o600

    output = capsys.readouterr().out
    assert backups[0].name in output
    assert "default" in output
    assert "SNODO_TEST_MISSING_KEY" in output
    assert "local-cloud-key" not in output


def test_named_pull_fetches_named_config(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    _install_fetch(monkeypatch, {"model": "named"})
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)

    assert main(["config", "pull", "--named-config", "team"]) == 0

    assert yaml.safe_load(path.read_text())["model"] == "named"
    assert "team" in capsys.readouterr().out


def test_invalid_document_prints_paths_and_changes_nothing(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    original = path.read_bytes()
    _install_fetch(monkeypatch, {"providers": {"openai": {"bogus": True}}})
    _interactive(monkeypatch, "yes")

    assert main(["config", "pull"]) == 1

    output = _output(capsys)
    assert "providers.openai.bogus" in output
    assert "Hint:" in output
    assert path.read_bytes() == original
    assert _backups(path) == []


def test_unchanged_config_writes_nothing_not_even_backup(config_home, monkeypatch, capsys):
    _home, path = config_home
    local = {"cloud": {"api_key": "local"}, "integrations_file": "mine.yml"}
    document = {"model": "same", "providers": {"p": {"api_key_env": "SOME_KEY"}}}
    _write(path, {**document, **local})
    original = path.read_bytes()
    _install_fetch(monkeypatch, {**document, "cloud": {"api_key": "remote"}})
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected question"))

    assert main(["config", "pull"]) == 0

    assert "unchanged" in _output(capsys)
    assert path.read_bytes() == original
    assert _backups(path) == []


@pytest.mark.parametrize("answer", ["yes", "y", "YeS"])
def test_yes_answers_accept_changes(config_home, monkeypatch, answer):
    _home, path = config_home
    _write(path, {"model": "local"})
    _install_fetch(monkeypatch, {"providers": {"p": {"base_url": "https://new.invalid"}}})
    _interactive(monkeypatch, answer)

    assert main(["config", "pull"]) == 0
    assert yaml.safe_load(path.read_text())["providers"]["p"]["base_url"] == "https://new.invalid"
    assert len(_backups(path)) == 1


@pytest.mark.parametrize("answer", ["no", "n", "", "other"])
def test_other_answers_change_nothing(config_home, monkeypatch, answer):
    _home, path = config_home
    _write(path, {"model": "local"})
    original = path.read_bytes()
    _install_fetch(monkeypatch, {"providers": {"p": {"base_url": "https://new.invalid"}}})
    _interactive(monkeypatch, answer)

    assert main(["config", "pull"]) == 1
    assert path.read_bytes() == original
    assert _backups(path) == []


def test_no_terminal_refuses_unless_yes(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    original = path.read_bytes()
    _install_fetch(monkeypatch, {"providers": {"p": {"base_url": "https://new.invalid"}}})
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected question"))

    assert main(["config", "pull"]) == 1
    assert "--yes" in _output(capsys)
    assert path.read_bytes() == original
    assert _backups(path) == []

    assert main(["config", "pull", "--yes"]) == 0
    assert yaml.safe_load(path.read_text())["providers"]["p"]["base_url"] == "https://new.invalid"
    assert len(_backups(path)) == 1


def test_out_writes_document_only_without_backup_or_question(config_home, monkeypatch, tmp_path, capsys):
    _home, path = config_home
    _write(path, {"model": "local", "cloud": {"api_key": "local-key"}, "integrations_file": "mine.yml"})
    original = path.read_bytes()
    target = tmp_path / "pulled.yml"
    _install_fetch(monkeypatch, {"model": "shared", "providers": {"p": {"api_key_env": "X"}}})
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected question"))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)

    assert main(["config", "pull", "--out", str(target)]) == 0

    assert yaml.safe_load(target.read_text(encoding="utf-8")) == {
        "model": "shared",
        "providers": {"p": {"api_key_env": "X"}},
    }
    assert target.stat().st_mode & 0o777 == 0o600
    assert path.read_bytes() == original
    assert _backups(path) == []
    assert str(target) in capsys.readouterr().out


def test_out_refuses_existing_file(config_home, monkeypatch, tmp_path, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    original = path.read_bytes()
    target = tmp_path / "existing.yml"
    target.write_text("old: content\n", encoding="utf-8")
    _install_fetch(monkeypatch, {"model": "shared"})

    assert main(["config", "pull", "--out", str(target)]) == 1

    assert target.read_text(encoding="utf-8") == "old: content\n"
    assert path.read_bytes() == original
    assert _backups(path) == []
    assert "exists" in _output(capsys)


def test_no_sign_in_is_refused_without_fetch(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    original = path.read_bytes()
    monkeypatch.setattr(config_pull_cmd, "resolve_cloud_credential", lambda config: (None, False))
    monkeypatch.setattr(config_pull_cmd, "fetch_shared_config", lambda *a, **k: pytest.fail("unexpected fetch"))

    assert main(["config", "pull"]) == 1
    assert "snodo cloud login" in _output(capsys)
    assert path.read_bytes() == original


def test_api_key_only_is_not_used(config_home, monkeypatch, capsys):
    _home, path = config_home
    secret = "sndo_live_secret_api_key_value"
    _write(path, {"model": "local", "cloud": {"api_key": secret}})
    original = path.read_bytes()
    monkeypatch.setattr(config_pull_cmd, "resolve_cloud_credential", lambda config: (secret, False))
    monkeypatch.setattr(config_pull_cmd, "fetch_shared_config", lambda *a, **k: pytest.fail("unexpected fetch"))

    assert main(["config", "pull"]) == 1
    output = _output(capsys)
    assert "snodo cloud login" in output
    assert secret not in output
    assert path.read_bytes() == original


def test_no_config_address_names_discover_and_option(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local", "cloud": {"base_url": "https://api.custom.invalid"}})
    original = path.read_bytes()
    monkeypatch.setattr(config_pull_cmd, "fetch_shared_config", lambda *a, **k: pytest.fail("unexpected fetch"))

    assert main(["config", "pull"]) == 1
    output = _output(capsys)
    assert "snodo cloud discover <url>" in output
    assert "--config-api-url" in output
    assert path.read_bytes() == original


def test_missing_keys_are_listed_by_name(config_home, monkeypatch, tmp_path, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    keys = tmp_path / "keys"
    keys.mkdir()
    monkeypatch.setattr(config_pull, "provider_file", lambda name: keys / f"{name}.key")
    monkeypatch.delenv("MISSING_ENV_KEY", raising=False)
    document = {
        "providers": {
            "a": {"api_key_env": "MISSING_ENV_KEY"},
            "b": {"api_key": "@keys/missingfile.key"},
        }
    }
    _install_fetch(monkeypatch, document)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)

    assert main(["config", "pull", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "MISSING_ENV_KEY" in output
    assert "missingfile" in output


def test_command_keys_are_named_as_not_checked(config_home, monkeypatch, capsys):
    _home, path = config_home
    provider_command = "printf provider-command-secret"
    credential_command = "pass show credential-command-secret"
    document = {
        "model": "shared",
        "providers": {"p": {"api_key_ref": f"command:{provider_command}"}},
        "credentials": {"jira": {"api_key_ref": f"command:{credential_command}"}},
    }
    _write(path, {**document, "model": "local"})
    _install_fetch(monkeypatch, document)

    def fail(*args, **kwargs):
        raise AssertionError("no command may be run during a pull")

    monkeypatch.setattr(subprocess, "run", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)
    monkeypatch.setattr(os, "system", fail)

    assert main(["config", "pull", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "providers: p" in output
    assert "credentials: jira" in output
    assert "not checked" in output
    assert "snodo models --check" in output
    assert "No key files or environment variables are missing." not in output
    assert provider_command not in output
    assert credential_command not in output


def test_without_command_keys_still_prints_nothing_is_missing(config_home, monkeypatch, capsys):
    _home, path = config_home
    monkeypatch.setenv("PRESENT_KEY", "present-value")
    document = {
        "model": "shared",
        "providers": {"p": {"api_key_env": "PRESENT_KEY"}},
    }
    _write(path, {**document, "model": "local"})
    _install_fetch(monkeypatch, document)

    assert main(["config", "pull", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "No key files or environment variables are missing." in output
    assert "not checked" not in output


def test_missing_keys_are_listed_next_to_unchecked_command_keys(
    config_home, monkeypatch, tmp_path, capsys
):
    _home, path = config_home
    keys = tmp_path / "keys"
    keys.mkdir()
    monkeypatch.setattr(config_pull, "provider_file", lambda name: keys / f"{name}.key")
    monkeypatch.delenv("MISSING_ENV_KEY", raising=False)
    document = {
        "model": "shared",
        "providers": {
            "a": {"api_key_env": "MISSING_ENV_KEY"},
            "b": {"api_key": "@keys/missingfile.key"},
            "c": {"api_key_ref": "command:printf command-output-secret"},
        },
        "credentials": {
            "d": {"api_key_ref": "command:pass show credential-command-secret"}
        },
    }
    _write(path, {**document, "model": "local"})
    _install_fetch(monkeypatch, document)

    assert main(["config", "pull", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "Missing key files and environment variables:" in output
    assert "MISSING_ENV_KEY" in output
    assert "missingfile" in output
    assert "providers: c" in output
    assert "credentials: d" in output
    assert "not checked" in output
    assert "snodo models --check" in output
    assert "No key files or environment variables are missing." not in output
    assert "command-output-secret" not in output
    assert "credential-command-secret" not in output


def test_dropped_providers_and_credentials_are_named_before_question(
    config_home, monkeypatch, capsys
):
    _home, path = config_home
    current = {
        "providers": {
            "old": {"auth": "chatgpt-oauth"},
            "literal": {"api_key": "sk-old-dropped-secret"},
        },
        "credentials": {"jira": {"api_key_env": "OLD_JIRA_TOKEN"}},
    }
    original = _write(path, current)
    _install_fetch(monkeypatch, {})
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    seen: list[str] = []

    def answer(prompt):
        seen.append(capsys.readouterr().out)
        return "no"

    monkeypatch.setattr("builtins.input", answer)

    assert main(["config", "pull"]) == 1
    assert len(seen) == 1
    before = seen[0]
    assert "Dropped providers: literal, old; credentials: jira." in before
    assert "sk-old-dropped-secret" not in before
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_dropped_providers_and_credentials_are_named_with_yes(
    config_home, monkeypatch, capsys
):
    _home, path = config_home
    current = {
        "providers": {"old": {"auth": "chatgpt-oauth"}},
        "credentials": {"jira": {"api_key_env": "OLD_JIRA_TOKEN"}},
    }
    _write(path, current)
    _install_fetch(monkeypatch, {})
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("unexpected question"))

    assert main(["config", "pull", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "Dropped providers: old; credentials: jira." in output


def test_literal_key_in_old_file_is_named_by_provider_only(config_home, monkeypatch, capsys):
    _home, path = config_home
    secret = "sk-old-literal-secret-value"
    _write(
        path,
        {
            "model": "local",
            "providers": {"openai": {"api_key": secret}},
        },
    )
    document = {"providers": {"openai": {"api_key_env": "OPENAI_API_KEY"}}}
    _install_fetch(monkeypatch, document)
    _interactive(monkeypatch, "yes")

    assert main(["config", "pull"]) == 0
    output = _output(capsys)
    assert secret not in output
    assert "openai" in output
    assert "backup" in output and "holds" in output
    backups = _backups(path)
    assert len(backups) == 1
    assert secret in backups[0].read_text(encoding="utf-8")
    assert secret not in path.read_text(encoding="utf-8")


def test_config_changed_during_question_refuses_write(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    _install_fetch(monkeypatch, {"providers": {"p": {"base_url": "https://new.invalid"}}})
    changed = "model: changed-externally\n"
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)

    def answer(prompt):
        path.write_text(changed, encoding="utf-8")
        return "yes"

    monkeypatch.setattr("builtins.input", answer)

    assert main(["config", "pull"]) == 1
    assert path.read_text(encoding="utf-8") == changed
    assert "changed on disk" in _output(capsys)


def test_missing_program_is_named_before_question(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    document = {
        "model": "shared",
        "providers": {
            "a": {"api_key_ref": "command:security find-generic-password -s a-secret"},
            "b": {"api_key_ref": "command:security find-generic-password -s b-secret"},
        },
        "credentials": {
            "jira": {"api_key_ref": "command:security find-generic-password -s c-secret"}
        },
    }
    _install_fetch(monkeypatch, document)
    monkeypatch.setattr(
        config_pull_cmd.shutil,
        "which",
        lambda program: None if program == "security" else f"/usr/bin/{program}",
    )
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    seen: list[str] = []

    def answer(prompt):
        seen.append(capsys.readouterr().out)
        return "no"

    monkeypatch.setattr("builtins.input", answer)

    assert main(["config", "pull"]) == 1
    before = seen[0]
    assert (
        "3 keys come from a program that is not here: "
        "the macOS Keychain (`security`)." in before
    )
    assert "Store those keys on this computer with `snodo config add`" in before
    assert "or take another config" in before
    new_lines = [
        line
        for line in before.splitlines()
        if "program that is not here" in line
        or "Store those keys" in line
        or "no model will answer" in line
    ]
    assert len(new_lines) == 3
    assert all("secret" not in line for line in new_lines)


def test_existing_program_is_not_reported_missing(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    document = {
        "model": "shared",
        "providers": {
            "p": {"api_key_ref": "command:security find-generic-password -s secret"}
        },
    }
    _install_fetch(monkeypatch, document)
    monkeypatch.setattr(
        config_pull_cmd.shutil,
        "which",
        lambda program: "/usr/bin/security" if program == "security" else None,
    )
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)

    assert main(["config", "pull", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "program that is not here" not in output
    assert "macOS Keychain" not in output
    assert "no model will answer" not in output


def test_missing_program_next_to_environment_key(config_home, monkeypatch, capsys):
    _home, path = config_home
    _write(path, {"model": "local"})
    monkeypatch.setenv("PRESENT_SHARED_KEY", "present-value")
    document = {
        "model": "shared",
        "providers": {
            "env": {"api_key_env": "PRESENT_SHARED_KEY"},
            "mac": {"api_key_ref": "command:security find-generic-password -s one"},
        },
        "credentials": {
            "mac2": {"api_key_ref": "command:security find-generic-password -s two"}
        },
    }
    _install_fetch(monkeypatch, document)
    monkeypatch.setattr(
        config_pull_cmd.shutil,
        "which",
        lambda program: None if program == "security" else f"/usr/bin/{program}",
    )
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("sys.stdout.isatty", lambda: False)

    assert main(["config", "pull", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "2 keys come from a program that is not here" in output
    assert "the macOS Keychain (`security`)" in output
    assert "no model will answer" not in output


def test_no_readable_key_keeps_default_no_and_says_no_model_will_answer(
    config_home, monkeypatch, capsys
):
    _home, path = config_home
    original = _write(path, {"model": "local"})
    monkeypatch.delenv("MISSING_SHARED_KEY", raising=False)
    document = {
        "model": "shared",
        "providers": {
            "env": {"api_key_env": "MISSING_SHARED_KEY"},
            "mac": {"api_key_ref": "command:security find-generic-password -s one"},
        },
        "credentials": {
            "mac2": {"api_key_ref": "command:security find-generic-password -s two"}
        },
    }
    _install_fetch(monkeypatch, document)
    monkeypatch.setattr(
        config_pull_cmd.shutil,
        "which",
        lambda program: None if program == "security" else f"/usr/bin/{program}",
    )
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    seen: list[tuple[str, str]] = []

    def answer(prompt):
        seen.append((prompt, capsys.readouterr().out))
        return ""

    monkeypatch.setattr("builtins.input", answer)

    assert main(["config", "pull"]) == 1
    prompt, before = seen[0]
    assert "[y/N]" in prompt
    assert "no model will answer" in before
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_summary_for_empty_config_and_out_still_writes_whole_config(
    config_home, monkeypatch, tmp_path, capsys
):
    _home, path = config_home
    document = {
        "model": "shared-model",
        "llm": {
            "coder": {"model": "coder-model"},
            "validator": {"model": "validator-model"},
            "classifier": {"model": "classifier-model"},
            "recon": {"models": ["recon-model-a", "recon-model-b"]},
        },
        "providers": {
            "alpha": {"api_key_env": "ALPHA_KEY"},
            "beta": {"api_key_env": "BETA_KEY"},
        },
    }
    _install_fetch(monkeypatch, document)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    seen: list[str] = []

    def answer(prompt):
        seen.append(capsys.readouterr().out)
        return "no"

    monkeypatch.setattr("builtins.input", answer)

    assert main(["config", "pull"]) == 1
    before = seen[0]
    assert "Changes to confirm:" in before
    assert "model: shared-model" in before
    assert "coder: coder-model" in before
    assert "validator: validator-model" in before
    assert "classifier: classifier-model" in before
    assert "recon: recon-model-a, recon-model-b" in before
    assert "providers: alpha, beta" in before
    assert "providers.alpha.api_key_env" not in before

    target = tmp_path / "pulled.yml"
    assert main(["config", "pull", "--out", str(target)]) == 0
    assert yaml.safe_load(target.read_text(encoding="utf-8")) == document


def test_full_change_list_for_existing_config(config_home, monkeypatch, capsys):
    _home, path = config_home
    current = {
        "model": "local-model",
        "providers": {"a": {"base_url": "https://old.invalid"}},
    }
    _write(path, current)
    document = {
        "model": "shared-model",
        "providers": {"a": {"base_url": "https://new.invalid"}},
    }
    _install_fetch(monkeypatch, document)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    seen: list[str] = []

    def answer(prompt):
        seen.append(capsys.readouterr().out)
        return "no"

    monkeypatch.setattr("builtins.input", answer)

    assert main(["config", "pull"]) == 1
    before = seen[0]
    assert "Changes to confirm:" in before
    assert "providers.a.base_url: base_url changed from https://old.invalid" in before
    assert "providers: a" not in before


def test_missing_command_program_check_runs_no_command_and_helper_is_silent(
    monkeypatch, capsys
):
    def fail(*args, **kwargs):
        raise AssertionError("no command may be run during a pull")

    monkeypatch.setattr(subprocess, "run", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)
    monkeypatch.setattr(os, "system", fail)
    monkeypatch.setattr(config_pull_cmd.shutil, "which", lambda program: None)
    document = {
        "providers": {
            "a": {"api_key_ref": "command:security find-generic-password -s one"},
            "b": {"api_key_ref": "command:pass show two"},
        },
        "credentials": {
            "c": {"api_key_ref": "command:security find-generic-password -s three"}
        },
    }

    assert config_pull_cmd.missing_command_programs(document) == {
        "pass": 1,
        "security": 2,
    }
    assert capsys.readouterr() == ("", "")
