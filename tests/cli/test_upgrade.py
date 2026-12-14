"""Tests for the upgrade runner; no installer process is started."""

from unittest.mock import Mock

import pytest

from snodo.cli.upgrade import run_upgrade


@pytest.fixture
def options():
    return {
        "installed": "1.0.0",
        "latest": "2.0.0",
        "command": "curl -fsSL https://snodo.dev/install | bash",
        "assume_yes": False,
        "is_tty": True,
        "run": Mock(return_value=17),
        "confirm": Mock(return_value=True),
    }


def test_lookup_failure(options, capsys):
    options["latest"] = None
    assert run_upgrade(**options) == 1
    assert "Could not determine" in capsys.readouterr().err
    options["run"].assert_not_called()
    options["confirm"].assert_not_called()


@pytest.mark.parametrize("latest", ["1.0.0", "0.9.0", "3.0.0rc1"])
def test_already_current(options, latest, capsys):
    options["latest"] = latest
    assert run_upgrade(**options) == 0
    assert capsys.readouterr().out == "snodo 1.0.0 is already up to date.\n"
    options["run"].assert_not_called()
    options["confirm"].assert_not_called()


def test_no_terminal(options, capsys):
    options["is_tty"] = False
    assert run_upgrade(**options) == 2
    error = capsys.readouterr().err
    assert "terminal" in error and "--yes" in error
    options["run"].assert_not_called()
    options["confirm"].assert_not_called()


def test_declined(options, capsys):
    options["confirm"].return_value = False
    assert run_upgrade(**options) == 0
    output = capsys.readouterr().out
    assert "1.0.0" in output and "2.0.0" in output
    assert options["command"] in output
    assert "Upgrade cancelled." in output
    options["confirm"].assert_called_once_with("Run it now? [y/N] ")
    options["run"].assert_not_called()


def test_accepted_returns_installer_status(options):
    assert run_upgrade(**options) == 17
    options["confirm"].assert_called_once()
    options["run"].assert_called_once_with(options["command"])


def test_yes_skips_prompt_without_terminal(options):
    options.update(assume_yes=True, is_tty=False)
    assert run_upgrade(**options) == 17
    options["confirm"].assert_not_called()
    options["run"].assert_called_once_with(options["command"])


@pytest.mark.parametrize("assume_yes", [False, True])
def test_windows(options, monkeypatch, capsys, assume_yes):
    monkeypatch.setattr("snodo.cli.upgrade.sys.platform", "win32")
    options["assume_yes"] = assume_yes
    assert run_upgrade(**options) == 1
    assert "Unix shell" in capsys.readouterr().err
    options["confirm"].assert_not_called()
    options["run"].assert_not_called()


def test_invalid_version(options, capsys):
    options["latest"] = "invalid"
    assert run_upgrade(**options) == 1
    assert "Could not compare" in capsys.readouterr().err
    options["run"].assert_not_called()
