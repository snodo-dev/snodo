"""Tests for upgrading a snodo that runs from a source checkout."""

from __future__ import annotations

from unittest.mock import Mock

from snodo.cli.upgrade import run_upgrade


def _options(**overrides):
    options = {
        "installed": "0.28.3+b2978",
        "latest": "0.41.4",
        "command": "curl -fsSL https://snodo.dev/install | bash",
        "assume_yes": False,
        "is_tty": True,
        "run": Mock(return_value=0),
        "confirm": Mock(return_value=False),
    }
    options.update(overrides)
    return options


def test_source_checkout_is_named_and_declined_without_yes(capsys):
    options = _options()
    assert run_upgrade(**options) == 0
    output = capsys.readouterr().out
    assert "source checkout" in output
    assert "0.28.3+b2978" in output
    assert "released version from PyPI" in output
    assert "Upgrade cancelled." in output
    options["confirm"].assert_called_once()
    options["run"].assert_not_called()


def test_source_checkout_is_replaced_when_person_says_yes(capsys):
    options = _options(assume_yes=True, confirm=Mock(return_value=False))
    assert run_upgrade(**options) == 0
    output = capsys.readouterr().out
    assert "source checkout" in output
    options["confirm"].assert_not_called()
    options["run"].assert_called_once_with(options["command"])


def test_source_checkout_without_terminal_needs_yes(capsys):
    options = _options(is_tty=False)
    assert run_upgrade(**options) == 2
    captured = capsys.readouterr()
    assert "source checkout" in captured.out
    assert "terminal" in captured.err and "--yes" in captured.err
    options["confirm"].assert_not_called()
    options["run"].assert_not_called()


def test_released_install_does_not_mention_source_checkout(capsys):
    options = _options(
        installed="1.0.0", latest="2.0.0", confirm=Mock(return_value=True)
    )
    assert run_upgrade(**options) == 0
    output = capsys.readouterr().out
    assert "source checkout" not in output
    assert "Upgrade snodo 1.0.0 to 2.0.0:" in output
    options["run"].assert_called_once_with(options["command"])


def test_newest_version_already_installed(capsys):
    options = _options(
        installed="2.0.0", latest="2.0.0", confirm=Mock(return_value=True)
    )
    assert run_upgrade(**options) == 0
    output = capsys.readouterr().out
    assert "snodo 2.0.0 is already up to date." in output
    assert "source checkout" not in output
    options["run"].assert_not_called()


def test_failed_installation_returns_error_without_success_message(capsys):
    options = _options(assume_yes=True, run=Mock(return_value=1))
    assert run_upgrade(**options) == 1
    output = capsys.readouterr().out
    assert "Updated" not in output
    assert "Installed" not in output
    options["run"].assert_called_once_with(options["command"])
