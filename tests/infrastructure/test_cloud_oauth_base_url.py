"""OAuth discovery and sign-out behavior for configured cloud deployments."""

import httpx

from snodo.infrastructure.cloud_oauth_client import CloudOAuthClient


def test_metadata_resolution_respects_custom_and_default_deployments():
    requests = []

    def respond(request):
        requests.append(str(request.url))
        return httpx.Response(200, json={})

    transport = httpx.Client(transport=httpx.MockTransport(respond))
    custom = CloudOAuthClient({"cloud": {"base_url": "https://self-host.example/api"}}, http_client=transport)
    assert custom.metadata_url is None
    try:
        custom.discover()
    except RuntimeError as error:
        assert "No cloud sign-in server is configured" in str(error)
    else:
        raise AssertionError("discovery should fail when OAuth is not configured")
    assert requests == []

    configured = CloudOAuthClient(
        {"cloud": {"base_url": "https://self-host.example/api", "oauth_metadata_url": "https://login.example/metadata"}},
        http_client=transport,
    )
    assert configured.metadata_url == "https://login.example/metadata"
    try:
        configured.discover()
    except RuntimeError as error:
        assert "OAuth metadata is missing required endpoint" in str(error)
    else:
        raise AssertionError("the mock response should be rejected as incomplete metadata")
    assert requests == ["https://login.example/metadata"]
    default = CloudOAuthClient({}, http_client=transport)
    assert default.metadata_url == "https://mcp-auth.snodo.dev/.well-known/oauth-authorization-server"
    transport.close()


def test_login_stops_with_configuration_command_without_discovery(monkeypatch, tmp_path, capsys):
    from unittest.mock import MagicMock

    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    manager = MagicMock()
    manager.load.return_value = {"cloud": {"base_url": "https://self-host.example/api"}}
    monkeypatch.setattr("snodo.config.ConfigManager", lambda: manager)
    calls = []

    class Client:
        metadata_url = None

        def __init__(self, _config):
            pass

        def discover(self):
            calls.append("discovery")

    monkeypatch.setattr("snodo.infrastructure.cloud_oauth_client.CloudOAuthClient", Client)
    from snodo.cli.commands.cloud_cmd import cloud_login_command

    assert cloud_login_command() == 1
    assert calls == []
    message = capsys.readouterr().err
    assert "cloud.oauth_metadata_url" in message
    assert "snodo cloud set-base-url --oauth-metadata-url <url>" in message


def test_logout_and_connect_clear_local_login_without_revocation(monkeypatch, tmp_path, capsys):
    from unittest.mock import MagicMock

    from snodo.infrastructure.cloud_oauth_store import CloudOAuthState, load_oauth_state, save_oauth_state

    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    manager = MagicMock()
    manager.load.return_value = {"cloud": {"base_url": "https://self-host.example/api"}}
    monkeypatch.setattr("snodo.config.ConfigManager", lambda: manager)
    revocations = []

    class Client:
        metadata_url = None

        def __init__(self, _config):
            pass

        def discover(self):
            raise AssertionError("must not discover")

        def revoke(self, *_args):
            revocations.append(True)

    monkeypatch.setattr("snodo.infrastructure.cloud_oauth_client.CloudOAuthClient", Client)
    from snodo.cli.commands.cloud_cmd import cloud_connect_command, cloud_logout_command

    save_oauth_state(CloudOAuthState("client", "access", "refresh"))
    assert cloud_logout_command() == 0
    assert load_oauth_state().access_token is None
    assert "revocation was skipped because no sign-in server is configured" in capsys.readouterr().out

    save_oauth_state(CloudOAuthState("client", "access", "refresh"))
    assert cloud_connect_command("sndo_live_valid") == 0
    assert load_oauth_state().access_token is None
    assert "revocation was skipped because no sign-in server is configured" in capsys.readouterr().out
    assert revocations == []
