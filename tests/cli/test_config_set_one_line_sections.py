"""Tests for editing settings written on one line in config.yml."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from snodo.cli.commands import config_unset
from snodo.cli.main import main


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "snodo"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    path = home / "config.yml"

    def write(text: str) -> Path:
        path.write_bytes(text.encode("utf-8"))
        os.chmod(path, 0o600)
        return path

    return home, path, write


def _output(capsys) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


def test_change_inside_one_line_section_keeps_list_and_comment(config_home):
    _home, path, write = config_home
    original = (
        "# top comment\n"
        "llm:\n"
        "  validator: {model: ocgo2/a, fallback: [a, b]}  # keep\n"
        "model: keep\n"
    )
    write(original)

    assert main(["config", "set", "llm.validator.model", "ocgo/b"]) == 0

    text = path.read_text(encoding="utf-8")
    parsed = yaml.safe_load(text)
    assert parsed == {
        "llm": {"validator": {"model": "ocgo/b", "fallback": ["a", "b"]}},
        "model": "keep",
    }
    assert "fallback: [a, b]" in text
    assert "# keep" in text
    assert text.startswith("# top comment\n")
    assert text.endswith("model: keep\n")


def test_addition_inside_one_line_section_keeps_list(config_home, capsys):
    _home, path, write = config_home
    original = (
        "llm:\n"
        "  validator: {model: old-model, fallback: [a, b]}\n"
    )
    write(original)

    assert main(["config", "set", "llm.validator.max_tool_turns", "7"]) == 0

    text = path.read_text(encoding="utf-8")
    assert yaml.safe_load(text) == {
        "llm": {
            "validator": {
                "model": "old-model",
                "fallback": ["a", "b"],
                "max_tool_turns": 7,
            }
        }
    }
    assert "fallback: [a, b]" in text
    assert "llm.validator.max_tool_turns" in _output(capsys)


def test_change_and_addition_inside_nested_one_line_section(config_home):
    _home, path, write = config_home
    original = "llm: {validator: {model: ocgo2/a, fallback: [a, b]}}\n"
    write(original)

    assert main(["config", "set", "llm.validator.model", "ocgo/b"]) == 0
    assert main(["config", "set", "llm.coder.model", "ocgo/c"]) == 0

    text = path.read_text(encoding="utf-8")
    assert yaml.safe_load(text) == {
        "llm": {
            "validator": {"model": "ocgo/b", "fallback": ["a", "b"]},
            "coder": {"model": "ocgo/c"},
        }
    }
    assert "fallback: [a, b]" in text


def test_unreadable_edit_with_stand_in_leaves_file_unchanged(
    config_home, capsys, monkeypatch
):
    import snodo.config as config_module

    _home, path, write = config_home
    original = (
        "llm:\n"
        "  validator: {model: ocgo2/a, fallback: [a, b]}\n"
    )
    write(original)
    real_load = yaml.safe_load
    unreadable = "secret-config-value"

    def broken_load(text):
        if text == original:
            return real_load(text)
        raise yaml.YAMLError(unreadable)

    monkeypatch.setattr(config_module.yaml, "safe_load", broken_load)

    assert main(["config", "set", "llm.validator.model", "ocgo/b"]) == 1

    assert path.read_bytes() == original.encode("utf-8")
    output = _output(capsys)
    assert "llm.validator.model" in output
    assert unreadable not in output
    assert "ocgo/b" not in output


def test_readable_but_wrong_value_with_stand_in_leaves_file_unchanged(
    config_home, capsys, monkeypatch
):
    import snodo.config as config_module

    _home, path, write = config_home
    original = "llm:\n  validator: {model: ocgo2/a}\n"
    write(original)
    real_load = yaml.safe_load

    def wrong_load(text):
        parsed = real_load(text)
        if parsed == {"llm": {"validator": {"model": "ocgo/b"}}}:
            return {"llm": {"validator": {"model": "not-the-requested-value"}}}
        return parsed

    monkeypatch.setattr(config_module.yaml, "safe_load", wrong_load)

    assert main(["config", "set", "llm.validator.model", "ocgo/b"]) == 1

    assert path.read_bytes() == original.encode("utf-8")
    output = _output(capsys)
    assert "llm.validator.model" in output
    assert "not-the-requested-value" not in output
    assert "ocgo/b" not in output


def test_unset_unreadable_edit_with_stand_in_leaves_file_unchanged(
    config_home, capsys, monkeypatch
):
    _home, path, write = config_home
    original = (
        "llm:\n"
        "  validator: {model: ocgo2/a, fallback: [a, b]}\n"
    )
    write(original)
    real_load = config_unset.yaml.safe_load
    calls = {"count": 0}

    def broken_load(text):
        calls["count"] += 1
        if calls["count"] == 1:
            return real_load(text)
        raise yaml.YAMLError("secret-unset-value")

    monkeypatch.setattr(config_unset.yaml, "safe_load", broken_load)

    assert main(["config", "unset", "llm.validator.model"]) == 1

    assert path.read_bytes() == original.encode("utf-8")
    output = _output(capsys)
    assert "llm.validator.model" in output
    assert "secret-unset-value" not in output
    assert "ocgo2/a" not in output


def test_existing_block_section_edit_still_works(config_home, capsys):
    _home, path, write = config_home
    original = (
        "# top comment\n"
        "llm:\n"
        "  coder:\n"
        "    max_tool_turns: 6 # keep this\n"
    )
    write(original)

    assert main(["config", "set", "llm.coder.max_tool_turns", "12"]) == 0

    assert path.read_text(encoding="utf-8") == original.replace(
        "max_tool_turns: 6 # keep this", "max_tool_turns: 12 # keep this"
    )

def test_unset_inside_one_line_section_keeps_list_and_comment(tmp_path):
    from snodo.config import ConfigManager

    original = (
        "llm:\n"
        "  validator: {model: ocgo2/a, fallback: [a, b]}  # keep\n"
    )
    manager = ConfigManager(config_dir=tmp_path)
    manager.config_path.write_text(original, encoding="utf-8")

    manager.remove_value(("llm", "validator", "model"))

    text = manager.config_path.read_text(encoding="utf-8")
    assert yaml.safe_load(text) == {
        "llm": {"validator": {"fallback": ["a", "b"]}}
    }
    assert "fallback: [a, b]" in text
    assert "# keep" in text


def test_unset_inside_nested_one_line_section_keeps_list(tmp_path):
    from snodo.config import ConfigManager

    original = "llm: {validator: {model: ocgo2/a, fallback: [a, b]}}\n"
    manager = ConfigManager(config_dir=tmp_path)
    manager.config_path.write_text(original, encoding="utf-8")

    manager.remove_value(("llm", "validator", "model"))

    text = manager.config_path.read_text(encoding="utf-8")
    assert yaml.safe_load(text) == {
        "llm": {"validator": {"fallback": ["a", "b"]}}
    }
    assert "fallback: [a, b]" in text


def test_unset_one_line_section_removes_it_cleanly(config_home, capsys):
    _home, path, write = config_home
    original = (
        "model: keep\n"
        "llm:\n"
        "  validator: {model: ocgo2/a, fallback: [a, b]}\n"
    )
    write(original)

    assert main(["config", "unset", "llm.validator"]) == 0

    text = path.read_text(encoding="utf-8")
    assert yaml.safe_load(text) == {"model": "keep", "llm": {}}
    assert "llm.validator" in _output(capsys)
