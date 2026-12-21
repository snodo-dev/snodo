"""Cloud login reports only credential-free OAuth failure messages."""

from unittest.mock import MagicMock

import pytest

from snodo.cli.commands.cloud_cmd import cloud_login_command
from snodo.infrastructure.cloud_oauth_client import CloudOAuthError
from snodo.infrastructure.cloud_oauth_loopback import CloudOAuthLoopbackError


@pytest.fixture
def client(monkeypatch):
    manager = MagicMock()
    manager.load.return_value = {"cloud": {}}
    monkeypatch.setattr("snodo.config.ConfigManager", lambda: manager)
    monkeypatch.setattr("snodo.infrastructure.cloud_oauth_store.load_oauth_state", MagicMock())
    stub = MagicMock()
    stub.metadata_url = "https://cloud.example/metadata"
    monkeypatch.setattr("snodo.infrastructure.cloud_oauth_client.CloudOAuthClient", lambda _: stub)
    return stub


@pytest.mark.parametrize("message", [
    "OAuth metadata URL must use HTTPS",
    "OAuth request failed with HTTP status 403",
    "OAuth request failed: invalid_client",
    "x" * 250,
])
def test_oauth_error_reason(client, capsys, message):
    client.discover.side_effect = CloudOAuthError(message)
    assert cloud_login_command() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "Cloud sign-in failed. See the reason below, then run `snodo cloud login` again.",
        f"Reason: {message[:200]}",
    ]


@pytest.mark.parametrize(("message", "first_line"), [
    ("Timed out waiting for the OAuth callback.", "Cloud sign-in timed out. Run `snodo cloud login` and complete the browser prompt."),
    ("The authorization server returned an error.", "Cloud sign-in was denied. Run `snodo cloud login` to try again."),
    ("Pasted authorization code state did not match.", "Cloud sign-in code state did not match. Copy the complete code#state value and try again."),
])
def test_loopback_error_reason(client, monkeypatch, capsys, message, first_line):
    def fail(*_args):
        raise CloudOAuthLoopbackError(message)

    monkeypatch.setattr("snodo.infrastructure.cloud_oauth_loopback.receive_authorization_code", fail)
    assert cloud_login_command() == 1
    assert capsys.readouterr().err.splitlines() == [first_line, f"Reason: {message}"]


@pytest.mark.parametrize("message", ["Network error", "Server unreachable"])
def test_unreachable_oauth_error_keeps_specific_message(client, capsys, message):
    client.discover.side_effect = CloudOAuthError(message)
    assert cloud_login_command() == 1
    assert capsys.readouterr().err.splitlines() == [
        "Cloud sign-in server is unreachable. Check your connection and try again.",
        f"Reason: {message}",
    ]


def test_unexpected_error_does_not_expose_message(client, capsys):
    client.discover.side_effect = ValueError("secret-looking-string-123")
    assert cloud_login_command() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Cloud sign-in failed. Check your connection and try `snodo cloud login` again.\n"
