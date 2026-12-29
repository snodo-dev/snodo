"""Tests for the hidden API key prompt in `snodo config add`."""

from unittest.mock import patch

import pytest

from snodo.cli.commands import config_cmd
from snodo.cli.main import main
from snodo.config import ConfigManager


@pytest.fixture
def cli_config_dir(tmp_path):
    """Patch ConfigManager to use a temp directory for CLI tests."""
    with patch("snodo.cli.commands.config_cmd.ConfigManager") as mock_cls:
        real_mgr = ConfigManager(config_dir=tmp_path)
        mock_cls.return_value = real_mgr
        mock_cls.mask_key = ConfigManager.mask_key
        yield real_mgr


class TestConfigAddPrompt:
    def test_provider_key_asked_and_stored(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass", return_value="sk-prompted-secret") as getpass_mock:
            result = main(["config", "add", "nvidia"])
        assert result == 0
        getpass_mock.assert_called_once_with("API key for nvidia: ")
        assert cli_config_dir.get_key("nvidia") == "sk-prompted-secret"
        captured = capsys.readouterr()
        assert "Stored nvidia key" in captured.out
        assert "sk-prompted-secret" not in captured.out
        assert "sk-prompted-secret" not in captured.err

    def test_credential_key_asked_and_stored(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass", return_value="ghp-prompted-secret") as getpass_mock:
            result = main(["config", "add", "github", "--credential"])
        assert result == 0
        getpass_mock.assert_called_once_with("API key for github: ")
        assert cli_config_dir.get_credential_key("github") == "ghp-prompted-secret"
        captured = capsys.readouterr()
        assert "Stored github key" in captured.out
        assert "ghp-prompted-secret" not in captured.out
        assert "ghp-prompted-secret" not in captured.err

    def test_empty_answer_stores_nothing_and_fails(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass", return_value=""):
            result = main(["config", "add", "nvidia"])
        assert result == 1
        assert cli_config_dir.get_key("nvidia") is None
        assert "Error:" in capsys.readouterr().err

    def test_credential_empty_answer_stores_nothing_and_fails(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass", return_value=""):
            result = main(["config", "add", "github", "--credential"])
        assert result == 1
        assert "github" not in cli_config_dir.get_credentials()
        assert "Error:" in capsys.readouterr().err

    def test_ctrl_c_stores_nothing_and_fails(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass", side_effect=KeyboardInterrupt):
            result = main(["config", "add", "nvidia"])
        assert result == 1
        assert cli_config_dir.get_key("nvidia") is None
        assert "Error:" in capsys.readouterr().err

    def test_credential_ctrl_c_stores_nothing_and_fails(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass", side_effect=KeyboardInterrupt):
            result = main(["config", "add", "github", "--credential"])
        assert result == 1
        assert "github" not in cli_config_dir.get_credentials()
        assert "Error:" in capsys.readouterr().err

    def test_no_terminal_keeps_todays_error(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: False)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass") as getpass_mock:
            result = main(["config", "add", "nvidia"])
        assert result == 1
        getpass_mock.assert_not_called()
        err = capsys.readouterr().err
        assert "Provide exactly one API key or --ref credential reference" in err
        assert cli_config_dir.get_key("nvidia") is None

    def test_key_argument_still_works_without_prompt(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass") as getpass_mock:
            result = main(["config", "add", "openai", "sk-argument-key"])
        assert result == 0
        getpass_mock.assert_not_called()
        assert cli_config_dir.get_key("openai") == "sk-argument-key"
        captured = capsys.readouterr()
        assert "sk-argument-key" not in captured.out
        assert "sk-argument-key" not in captured.err

    def test_ref_still_works_without_prompt(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass") as getpass_mock:
            result = main(["config", "add", "github", "--ref", "env:GITHUB_TOKEN"])
        assert result == 0
        getpass_mock.assert_not_called()
        assert cli_config_dir.get_providers()["github"].api_key_ref == "env:GITHUB_TOKEN"

    def test_credential_ref_still_works_without_prompt(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass") as getpass_mock:
            result = main(["config", "add", "github", "--credential", "--ref", "env:GITHUB_TOKEN"])
        assert result == 0
        getpass_mock.assert_not_called()
        assert cli_config_dir.get_credentials()["github"].api_key_ref == "env:GITHUB_TOKEN"

    def test_key_and_ref_still_rejected_without_prompt(self, cli_config_dir, monkeypatch, capsys):
        monkeypatch.setattr(config_cmd.sys.stdin, "isatty", lambda: True)
        with patch("snodo.cli.commands.config_cmd.getpass.getpass") as getpass_mock:
            result = main(["config", "add", "github", "secret", "--ref", "env:GITHUB_TOKEN"])
        assert result == 1
        getpass_mock.assert_not_called()
        err = capsys.readouterr().err
        assert "exactly one" in err
        assert "secret" not in err
