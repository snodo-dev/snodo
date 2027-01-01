"""CLI coverage for coder, validator and recon reasoning effort."""

from unittest.mock import patch

import pytest

from snodo.cli.main import main
from snodo.config import ConfigManager
from snodo.infrastructure.config import REASONING_EFFORT_LEVELS, load_llm_config


def _assert_cli_set_get_and_clear(section, effort, tmp_path, capsys):
    key = f"llm.{section}.reasoning_effort"
    manager = ConfigManager(config_dir=tmp_path)
    with patch("snodo.cli.commands.config_cmd.ConfigManager", return_value=manager), patch(
        "snodo.infrastructure.config.load_llm_config",
        side_effect=lambda: load_llm_config(config_dir=tmp_path),
    ):
        assert main(["config", "get", key]) == 1
        assert f"Not set: {key}" in capsys.readouterr().err

        assert main(["config", "set", key, effort]) == 0
        capsys.readouterr()
        config = load_llm_config(config_dir=tmp_path)
        assert getattr(config, section).reasoning_effort == effort

        assert main(["config", "get", key]) == 0
        assert capsys.readouterr().out.strip() == effort

        assert main(["config", "set", key, ""]) == 0
        capsys.readouterr()
        config = load_llm_config(config_dir=tmp_path)
        assert getattr(config, section).reasoning_effort is None
        assert "reasoning_effort" not in manager.load().get("llm", {}).get(section, {})


def _assert_cli_rejects_invalid_value(section, tmp_path, capsys):
    key = f"llm.{section}.reasoning_effort"
    manager = ConfigManager(config_dir=tmp_path)
    with patch("snodo.cli.commands.config_cmd.ConfigManager", return_value=manager):
        assert main(["config", "set", key, "extreme"]) == 1
    error = capsys.readouterr().err
    assert f"Error: {key} must be one of:" in error
    for level in REASONING_EFFORT_LEVELS:
        assert level in error


@pytest.mark.parametrize("section", ["coder", "validator", "recon"])
@pytest.mark.parametrize("effort", REASONING_EFFORT_LEVELS)
def test_reasoning_effort_cli_set_get_and_clear(section, effort, tmp_path, capsys):
    _assert_cli_set_get_and_clear(section, effort, tmp_path, capsys)


@pytest.mark.parametrize("section", ["coder", "validator", "recon"])
def test_reasoning_effort_cli_rejects_invalid_value(section, tmp_path, capsys):
    _assert_cli_rejects_invalid_value(section, tmp_path, capsys)


def test_reasoning_effort_cli_round_trip_unset_invalid_and_clear(tmp_path, capsys):
    """Retain the original validator regression case alongside per-level cases."""
    _assert_cli_set_get_and_clear("validator", "low", tmp_path, capsys)
    _assert_cli_rejects_invalid_value("validator", tmp_path, capsys)
