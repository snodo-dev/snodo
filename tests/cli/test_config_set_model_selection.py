"""Tests for `snodo config set/get` on model_selection settings."""

from pathlib import Path

import pytest
import yaml

from snodo.cli.main import main


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "snodo"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    return home, home / "config.yml"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_set_and_get_text_value(config_home, capsys):
    _home, path = config_home
    _write(path, "model_selection:\n  selector: jev\n")

    assert main(["config", "set", "model_selection.model", "example/jev-1"]) == 0
    capsys.readouterr()
    assert main(["config", "get", "model_selection.model"]) == 0
    assert "example/jev-1" in capsys.readouterr().out
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["model_selection"]["model"] == "example/jev-1"

    assert main(["config", "set", "model_selection.scorer", "off"]) == 0
    capsys.readouterr()
    assert main(["config", "get", "model_selection.scorer"]) == 0
    assert capsys.readouterr().out.strip() == "off"


def test_set_and_get_number_value(config_home, capsys):
    _home, path = config_home
    _write(path, "model_selection:\n  selector: jev\n")

    assert main(["config", "set", "model_selection.temperature", "0.25"]) == 0
    capsys.readouterr()
    assert main(["config", "get", "model_selection.temperature"]) == 0
    assert capsys.readouterr().out.strip() == "0.25"
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["model_selection"]["temperature"] == 0.25


def test_set_and_get_list_value(config_home, capsys):
    _home, path = config_home
    _write(path, "model_selection:\n  selector: jev\n")

    assert main(["config", "set", "model_selection.applied_to", "[coder, validators]"]) == 0
    capsys.readouterr()
    assert main(["config", "get", "model_selection.applied_to"]) == 0
    output = capsys.readouterr().out
    assert "coder" in output and "validators" in output
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["model_selection"]["applied_to"] == [
        "coder",
        "validators",
    ]


def test_set_key_when_model_selection_section_is_missing(config_home, capsys):
    _home, path = config_home
    assert not path.exists()

    assert main(["config", "set", "model_selection.selector", "jev"]) == 0
    capsys.readouterr()
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {
        "model_selection": {"selector": "jev"}
    }
    assert main(["config", "get", "model_selection.selector"]) == 0
    assert capsys.readouterr().out.strip() == "jev"


def test_invalid_value_leaves_file_unchanged(config_home, capsys):
    _home, path = config_home
    _write(path, "model_selection:\n  selector: jev\n")
    before = path.read_bytes()

    assert main(["config", "set", "model_selection.objective", "not-an-objective"]) == 1
    error = capsys.readouterr().err
    assert "model_selection.objective" in error
    assert path.read_bytes() == before


def test_unknown_model_selection_key_is_refused(config_home, capsys):
    _home, path = config_home
    _write(path, "model_selection:\n  selector: jev\n")
    before = path.read_bytes()

    assert main(["config", "set", "model_selection.mystery", "value"]) == 1
    assert "Unknown config key: model_selection.mystery" in capsys.readouterr().err
    assert path.read_bytes() == before
    assert main(["config", "get", "model_selection.mystery"]) == 1
    assert "model_selection.mystery" in capsys.readouterr().err


def test_config_validation_copies_are_identical():
    root_dir = Path(__file__).resolve().parents[2]
    root = root_dir / "snodo/config_validation.py"
    core = root_dir / "packages/snodo-core/src/snodo/config_validation.py"
    assert root.read_text(encoding="utf-8") == core.read_text(encoding="utf-8")
