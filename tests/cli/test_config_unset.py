"""Tests for `snodo config unset`."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
import yaml

from snodo.cli.commands import config_unset
from snodo.cli.main import main
from snodo.config_store import CONFIG_BACKUP_ERROR, ConfigWriteError


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "snodo"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    path = home / "config.yml"

    def write(text: str, mode: int = 0o600) -> Path:
        path.write_bytes(text.encode("utf-8"))
        os.chmod(path, mode)
        return path

    return home, path, write


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.name}.bak-*"))


def _output(capsys) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


@pytest.mark.parametrize(
    "removed_line, key, value",
    [
        ("    model: coder-model  # coder inline\n", "llm.coder.model", "coder-model"),
        ("    max_tokens: 2048\n", "llm.coder.max_tokens", "2048"),
        ("    timeout_seconds: 60\n", "llm.coder.timeout_seconds", "60"),
    ],
)
def test_scalar_removed_from_start_middle_and_end_keeps_comments(
    config_home, capsys, removed_line, key, value
):
    _home, path, write = config_home
    original = (
        "# top comment\n"
        "model: keep\n"
        "llm:\n"
        "  # coder note\n"
        "  coder:\n"
        "    model: coder-model  # coder inline\n"
        "    max_tokens: 2048\n"
        "    timeout_seconds: 60\n"
        "  # validator note\n"
        "  validator:\n"
        "    model: validator-model\n"
    )
    write(original)

    assert main(["config", "unset", key]) == 0

    expected = original.replace(removed_line, "")
    assert path.read_text(encoding="utf-8") == expected
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == yaml.safe_load(expected)
    for comment in ("# top comment", "# coder note", "# validator note"):
        assert comment in path.read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert key in out
    # The backup's name holds the time of day, which can contain a short value.
    lines = [line for line in out.splitlines() if not line.startswith("Backup:")]
    assert value not in "\n".join(lines)


def test_only_child_of_section_becomes_empty_mapping(config_home, capsys):
    _home, path, write = config_home
    write(
        "model: keep\n"
        "llm:\n"
        "  coder:  # coder note\n"
        "    max_tokens: 5\n"
    )

    assert main(["config", "unset", "llm.coder.max_tokens"]) == 0

    text = path.read_text(encoding="utf-8")
    assert text == (
        "model: keep\n"
        "llm:\n"
        "  coder: {}  # coder note\n"
    )
    assert yaml.safe_load(text) == {"model": "keep", "llm": {"coder": {}}}
    assert len(_backups(path)) == 1


def test_nested_section_removes_everything_under_it(config_home, capsys):
    _home, path, write = config_home
    original = (
        "providers:\n"
        "  example:\n"
        "    base_url: http://example.test/v1\n"
        "    credentials:\n"
        "      token: example-token\n"
        "    api_key_ref: env:EXAMPLE\n"
        "  other:\n"
        "    base_url: http://other.test/v1\n"
        "# trailing comment\n"
        "model: keep\n"
    )
    write(original)

    assert main(["config", "unset", "providers.example"]) == 0

    text = path.read_text(encoding="utf-8")
    assert "example:" not in text
    assert "example-token" not in text
    assert "  other:\n    base_url: http://other.test/v1\n" in text
    assert "# trailing comment\n" in text
    assert yaml.safe_load(text) == {
        "providers": {"other": {"base_url": "http://other.test/v1"}},
        "model": "keep",
    }


def test_unknown_top_level_section_is_removed(config_home, capsys):
    _home, path, write = config_home
    original = (
        "oauth:\n"
        "  token: oauth-secret\n"
        "  nested:\n"
        "    x: y\n"
        "# keep comment\n"
        "model: keep\n"
    )
    write(original)

    assert main(["config", "unset", "oauth"]) == 0

    text = path.read_text(encoding="utf-8")
    assert "oauth" not in text
    assert "oauth-secret" not in text
    assert "# keep comment\n" in text
    assert yaml.safe_load(text) == {"model": "keep"}
    captured = capsys.readouterr()
    assert "Unset oauth" in captured.out


def test_missing_path_reports_not_set_without_backup_or_write(config_home, capsys):
    _home, path, write = config_home
    original = "model: keep\n"
    write(original)

    assert main(["config", "unset", "cloud.api_key"]) == 1

    assert "Not set: cloud.api_key" in _output(capsys)
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_backup_is_created_before_write(config_home, capsys, monkeypatch):
    home, path, write = config_home
    original = "model: keep\ncloud:\n  api_key: secret-value\n"
    write(original)
    real_write = config_unset.write_config
    observed: dict[str, object] = {}

    def checking_write(etag: str, text: str) -> None:
        backups = _backups(path)
        observed["backups"] = backups
        observed["content_at_write"] = path.read_bytes()
        real_write(etag, text)

    monkeypatch.setattr(config_unset, "write_config", checking_write)

    assert main(["config", "unset", "cloud.api_key"]) == 0

    backups = observed["backups"]
    assert isinstance(backups, list) and len(backups) == 1
    backup = backups[0]
    assert backup.parent == home
    assert re.fullmatch(r"config\.yml\.bak-\d{8}T\d{6}Z(?:-\d+)?", backup.name)
    assert backup.stat().st_mode & 0o777 == 0o600
    assert backup.read_text(encoding="utf-8") == original
    assert observed["content_at_write"] == original.encode("utf-8")
    assert path.stat().st_mode & 0o777 == 0o600
    assert backup.name in capsys.readouterr().out


def test_backup_failure_changes_nothing(config_home, capsys, monkeypatch):
    _home, path, write = config_home
    original = "model: keep\ncloud:\n  api_key: secret-value\n"
    write(original)

    def fail_backup():
        raise ConfigWriteError(CONFIG_BACKUP_ERROR)

    monkeypatch.setattr(config_unset, "backup_config", fail_backup)

    assert main(["config", "unset", "cloud.api_key"]) == 1

    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []
    output = _output(capsys)
    assert "backed up" in output
    assert "secret-value" not in output


def test_inline_mapping_is_left_unchanged_with_hand_edit_message(
    config_home, capsys
):
    _home, path, write = config_home
    original = (
        "providers:\n"
        "  example: {base_url: http://example.test/v1, api_key: inline-secret}\n"
        "model: keep\n"
    )
    write(original)

    assert main(["config", "unset", "providers.example.base_url"]) == 1

    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []
    output = _output(capsys)
    assert "by hand" in output
    assert "inline-secret" not in output


def test_secret_value_never_appears_in_output(config_home, capsys):
    _home, path, write = config_home
    secret = "sndo_secret_output_value_123"
    write(
        "cloud:\n"
        f"  api_key: {secret}\n"
        "  base_url: https://cloud.example.test\n"
    )

    assert main(["config", "unset", "cloud.api_key"]) == 0

    output = _output(capsys)
    assert "cloud.api_key" in output
    assert secret not in output
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {
        "cloud": {"base_url": "https://cloud.example.test"}
    }


def test_removal_that_would_invalidate_config_is_refused(config_home, capsys):
    _home, path, write = config_home
    original = "model_selection:\n  selector: jev\n"
    write(original)

    assert main(["config", "unset", "model_selection.selector"]) == 1

    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []
    output = _output(capsys)
    assert "would make the configuration invalid" in output
    assert "model_selection.selector" in output


def test_remaining_validation_problems_are_printed_after_removal(
    config_home, capsys
):
    _home, path, write = config_home
    write(
        "cloud:\n"
        "  api_key: old-secret\n"
        "  bogus: leftover\n"
        "model: keep\n"
    )

    assert main(["config", "unset", "cloud.api_key"]) == 0

    output = capsys.readouterr().out
    assert "cloud.bogus (cloud): Unknown configuration key. Hint:" in output
    assert "old-secret" not in output
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {
        "cloud": {"bogus": "leftover"},
        "model": "keep",
    }


def test_crlf_line_endings_and_owner_only_permissions_are_kept(config_home):
    _home, path, write = config_home
    original = (
        "model: keep\r\n"
        "llm:\r\n"
        "  coder:\r\n"
        "    max_tokens: 5\r\n"
        "  validator:\r\n"
        "    model: v\r\n"
    )
    write(original, mode=0o644)

    assert main(["config", "unset", "llm.coder.max_tokens"]) == 0

    data = path.read_bytes()
    assert b"\r\n" in data
    assert b"\n" not in data.replace(b"\r\n", b"")
    assert data == (
        "model: keep\r\n"
        "llm:\r\n"
        "  coder: {}\r\n"
        "  validator:\r\n"
        "    model: v\r\n"
    ).encode("utf-8")
    assert path.stat().st_mode & 0o777 == 0o600
