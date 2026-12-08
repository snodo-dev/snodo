"""CLI coverage for the validator reasoning-effort setting."""

from unittest.mock import patch

from snodo.cli.main import main
from snodo.config import ConfigManager
from snodo.infrastructure.config import load_llm_config


def test_reasoning_effort_cli_round_trip_unset_invalid_and_clear(tmp_path, capsys):
    manager = ConfigManager(config_dir=tmp_path)
    with patch("snodo.cli.commands.config_cmd.ConfigManager", return_value=manager), patch(
        "snodo.infrastructure.config.load_llm_config",
        side_effect=lambda: load_llm_config(config_dir=tmp_path),
    ):
        assert main(["config", "get", "llm.validator.reasoning_effort"]) == 1
        assert "Not set: llm.validator.reasoning_effort" in capsys.readouterr().err

        assert main(["config", "set", "llm.validator.reasoning_effort", "low"]) == 0
        capsys.readouterr()
        assert load_llm_config(config_dir=tmp_path).validator.reasoning_effort == "low"
        assert main(["config", "get", "llm.validator.reasoning_effort"]) == 0
        assert capsys.readouterr().out.strip() == "low"

        assert main(["config", "set", "llm.validator.reasoning_effort", "extreme"]) == 1
        assert "must be one of: low, medium, high" in capsys.readouterr().err

        assert main(["config", "set", "llm.validator.reasoning_effort", ""]) == 0
        capsys.readouterr()
        assert load_llm_config(config_dir=tmp_path).validator.reasoning_effort is None
        assert "reasoning_effort" not in manager.load().get("llm", {}).get("validator", {})
