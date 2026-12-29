"""Cloud login picks the pasted-code way when no browser can be opened."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest

from snodo.cli.commands import cloud_cmd
from snodo.cli.commands.cloud_cmd import can_open_browser, cloud_login_command
from snodo.infrastructure.cloud_oauth_client import CloudOAuthClient
from snodo.infrastructure.cloud_oauth_store import load_oauth_state

ORIGIN = "https://mcp-auth.snodo.dev"
STATE = "state-value"
PASTED = "auth-code#state-value"
ACCESS_TOKEN = "access-secret-token"
REFRESH_TOKEN = "refresh-secret-token"
VERIFIER = "verifier-secret"


def _clear_environment(monkeypatch):
    for name in (
        "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY",
        "DISPLAY", "WAYLAND_DISPLAY",
    ):
        monkeypatch.delenv(name, raising=False)


def _setup(monkeypatch, tmp_path, *, pasted=PASTED):
    _clear_environment(monkeypatch)
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    manager = MagicMock()
    manager.load.return_value = {
        "cloud": {"oauth_metadata_url": f"{ORIGIN}/metadata"},
    }
    monkeypatch.setattr("snodo.config.ConfigManager", lambda: manager)
    metadata = {
        "issuer": ORIGIN,
        "authorization_endpoint": f"{ORIGIN}/oauth/authorize",
        "token_endpoint": f"{ORIGIN}/oauth/token",
        "registration_endpoint": f"{ORIGIN}/oauth/register",
        "jwks_uri": f"{ORIGIN}/jwks",
    }
    monkeypatch.setattr(
        CloudOAuthClient, "_json_request", lambda self, *args, **kwargs: metadata,
    )
    monkeypatch.setattr(CloudOAuthClient, "register_client", lambda self: "client-id")
    exchanges = []

    def exchange(self, client_id, code, redirect_uri, verifier):
        exchanges.append((client_id, code, redirect_uri, verifier))
        return {
            "access_token": ACCESS_TOKEN,
            "refresh_token": REFRESH_TOKEN,
            "expires_in": 3600,
        }

    monkeypatch.setattr(CloudOAuthClient, "exchange_code", exchange)
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_client.oauth_state", lambda: STATE,
    )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_client.pkce_verifier", lambda: VERIFIER,
    )
    prompts = []

    def fake_input(prompt):
        prompts.append(prompt)
        if isinstance(pasted, BaseException):
            raise pasted
        return pasted

    monkeypatch.setattr("builtins.input", fake_input)
    return manager, exchanges, prompts


def _disable_browser_receiver(monkeypatch):
    calls = []

    def receive(*args, **kwargs):
        calls.append((args, kwargs))
        return "browser-code", "http://localhost:4312/callback"

    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_loopback.receive_authorization_code",
        receive,
    )
    return calls


def test_can_open_browser_is_false_in_ssh(monkeypatch):
    _clear_environment(monkeypatch)
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    assert can_open_browser() is False


def test_can_open_browser_is_false_on_linux_without_display(monkeypatch):
    _clear_environment(monkeypatch)
    monkeypatch.setattr(sys, "platform", "linux")
    assert can_open_browser() is False


def test_can_open_browser_is_true_on_linux_with_display(monkeypatch):
    _clear_environment(monkeypatch)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    assert can_open_browser() is True


def test_ssh_login_shows_link_and_question_and_signs_in(monkeypatch, tmp_path, capsys):
    manager, exchanges, prompts = _setup(monkeypatch, tmp_path)
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")

    assert cloud_login_command() == 0

    captured = capsys.readouterr()
    output = f"{captured.out}\n{captured.err}"
    lines = [line for line in captured.out.splitlines() if line.strip()]
    assert any(line.startswith(f"{ORIGIN}/oauth/authorize?") for line in lines)
    assert any("Paste the code shown in your browser" in line for line in lines)
    assert any("No browser" in line for line in lines)
    assert any(
        "No browser" in line and "pasted" in line.lower()
        for line in lines
    )
    assert prompts == ["Paste the code shown in your browser: "]
    assert exchanges[0][1] == "auth-code"
    assert exchanges[0][2] == f"{ORIGIN}/cli/code"
    assert exchanges[0][3] == VERIFIER
    assert load_oauth_state().access_token == ACCESS_TOKEN
    assert manager.set_value.call_args.args == (("cloud", "sync_enabled"), True)
    assert "auth-code" not in output
    assert ACCESS_TOKEN not in output
    assert REFRESH_TOKEN not in output
    assert VERIFIER not in output


def test_linux_without_display_uses_pasted_code(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")

    assert cloud_login_command() == 0

    captured = capsys.readouterr()
    assert "No browser" in captured.out
    assert "Paste the code shown in your browser" in captured.out
    assert "auth-code" not in captured.out
    assert ACCESS_TOKEN not in captured.out


def test_machine_with_browser_keeps_browser_flow(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path, pasted="unused")
    monkeypatch.setenv("DISPLAY", ":0")
    browser_calls = _disable_browser_receiver(monkeypatch)
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_loopback.receive_pasted_authorization_code",
        lambda *args, **kwargs: pytest.fail("unexpected pasted-code flow"),
    )

    assert cloud_login_command() == 0

    captured = capsys.readouterr()
    assert browser_calls
    assert "No browser" not in captured.out
    assert "Paste the code shown in your browser" not in captured.out
    assert "browser-code" not in captured.out
    assert ACCESS_TOKEN not in captured.out


def test_no_browser_option_stays_as_it_is(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_loopback.receive_authorization_code",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("unexpected browser flow"),
        ),
    )

    assert cloud_login_command(no_browser=True) == 0

    captured = capsys.readouterr()
    assert "No browser" not in captured.out
    assert "Paste the code shown in your browser" in captured.out
    assert "auth-code" not in captured.out


def test_wrong_pasted_state_fails_without_storing_or_showing_code(
    monkeypatch, tmp_path, capsys,
):
    manager, exchanges, _prompts = _setup(
        monkeypatch, tmp_path, pasted="auth-code#wrong-state",
    )
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")

    assert cloud_login_command() == 1

    captured = capsys.readouterr()
    output = f"{captured.out}\n{captured.err}"
    assert "state did not match" in captured.err.lower()
    assert "auth-code" not in output
    assert ACCESS_TOKEN not in output
    assert exchanges == []
    assert load_oauth_state().access_token is None
    assert manager.set_value.call_count == 0


def test_keyboard_interrupt_at_question_is_cancelled(
    monkeypatch, tmp_path, capsys,
):
    manager, exchanges, _prompts = _setup(
        monkeypatch, tmp_path, pasted=KeyboardInterrupt(),
    )
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")

    assert cloud_login_command() == 1

    captured = capsys.readouterr()
    assert "cancelled" in captured.err.lower()
    assert ACCESS_TOKEN not in captured.err
    assert exchanges == []
    assert load_oauth_state().access_token is None
    assert manager.set_value.call_count == 0


def test_pasted_flow_does_not_use_a_browser_receiver(monkeypatch, tmp_path, capsys):
    _setup(monkeypatch, tmp_path)
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.1 22")
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_loopback.receive_authorization_code",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("unexpected browser flow"),
        ),
    )

    assert cloud_login_command() == 0
    assert cloud_cmd.NO_BROWSER_NOTICE in capsys.readouterr().out
