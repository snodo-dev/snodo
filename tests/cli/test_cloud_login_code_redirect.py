"""Cloud login uses the discovered server's pasted-code redirect."""

from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest

from snodo.cli.commands.cloud_cmd import cloud_login_command
from snodo.infrastructure.cloud_oauth_client import CloudOAuthClient


def _setup(monkeypatch, tmp_path, origin):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    manager = MagicMock()
    manager.load.return_value = {"cloud": {"oauth_metadata_url": f"{origin}/metadata"}}
    monkeypatch.setattr("snodo.config.ConfigManager", lambda: manager)
    metadata = {
        "issuer": origin,
        "authorization_endpoint": f"{origin}/oauth/authorize",
        "token_endpoint": f"{origin}/oauth/token",
        "registration_endpoint": f"{origin}/oauth/register",
        "jwks_uri": f"{origin}/jwks",
    }
    monkeypatch.setattr(CloudOAuthClient, "_json_request", lambda self, *args, **kwargs: metadata)
    monkeypatch.setattr(CloudOAuthClient, "register_client", lambda self: "client")
    exchanges = []

    def exchange(self, client_id, code, redirect_uri, verifier):
        exchanges.append((client_id, code, redirect_uri, verifier))
        return {"access_token": "access-secret"}

    monkeypatch.setattr(CloudOAuthClient, "exchange_code", exchange)
    return exchanges


@pytest.mark.parametrize("origin", ["http://localhost:44551", "https://mcp-auth.snodo.dev"])
def test_pasted_code_uses_discovered_server(monkeypatch, tmp_path, capsys, origin):
    exchanges = _setup(monkeypatch, tmp_path, origin)
    redirects = []

    def receive(url, state, *, redirect_uri):
        redirects.append(redirect_uri)
        print(url)
        return "code-secret", redirect_uri

    monkeypatch.setattr("snodo.infrastructure.cloud_oauth_loopback.receive_pasted_authorization_code", receive)
    assert cloud_login_command(no_browser=True) == 0
    output = capsys.readouterr().out
    expected = f"{origin}/cli/code"
    url = next(line for line in output.splitlines() if line.startswith(origin))
    assert parse_qs(urlsplit(url).query)["redirect_uri"] == [expected]
    if origin.startswith("http://localhost"):
        assert "redirect_uri=http%3A%2F%2Flocalhost%3A44551%2Fcli%2Fcode" in url
    assert redirects == [expected]
    assert exchanges[0][2] == expected
    assert "code-secret" not in output and "access-secret" not in output


def test_exchange_uses_pasted_receiver_returned_redirect(monkeypatch, tmp_path):
    exchanges = _setup(monkeypatch, tmp_path, "https://mcp-auth.snodo.dev")
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_loopback.receive_pasted_authorization_code",
        lambda url, state, *, redirect_uri: ("code", "https://returned.example/callback"),
    )
    assert cloud_login_command(no_browser=True) == 0
    assert exchanges[0][2] == "https://returned.example/callback"


def test_browser_uses_loopback_redirect(monkeypatch, tmp_path):
    exchanges = _setup(monkeypatch, tmp_path, "http://localhost:44551")
    loopback = "http://localhost:4312/callback"

    def receive(auth_url, state):
        assert parse_qs(urlsplit(auth_url(loopback)).query)["redirect_uri"] == [loopback]
        return "code", loopback

    monkeypatch.setattr("snodo.infrastructure.cloud_oauth_loopback.receive_authorization_code", receive)
    assert cloud_login_command() == 0
    assert exchanges[0][2] == loopback
