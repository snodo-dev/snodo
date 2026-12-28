"""Authentication choices for managed serve tunnels."""

import re
from unittest.mock import MagicMock, patch

import typer
from typer.testing import CliRunner

from snodo.cli.commands import serve_cmd


def test_auth_defaults_and_accepts_supported_methods():
    assert serve_cmd._auth_methods(None) == ["oauth"]
    assert serve_cmd._auth_methods(["oauth"]) == ["oauth"]
    assert serve_cmd._auth_methods(["service-token"]) == ["service-token"]
    assert serve_cmd._auth_methods(["oauth", "service-token"]) == ["oauth", "service-token"]


def test_invalid_auth_value_is_named():
    try:
        serve_cmd._auth_methods(["client-credentials"])
    except ValueError as error:
        assert "client-credentials" in str(error)
    else:  # pragma: no cover
        raise AssertionError("invalid auth value was accepted")


def test_provision_request_omits_auth_unless_explicitly_passed():
    response = MagicMock(status_code=200)
    response.json.return_value = {"hostname": "x.tunnel.snodo.dev", "tunnel_token": "t"}
    with patch.object(serve_cmd, "_get_cloud_tunnel_api_url", return_value="https://cloud"), \
         patch("httpx.post", return_value=response) as post:
        serve_cmd._provision_tunnel("key", "project", "all", "short", "1")
        assert "auth" not in post.call_args.kwargs["json"]
        serve_cmd._provision_tunnel("key", "project", "all", "short", "1", auth=["service-token"])
        assert post.call_args.kwargs["json"]["auth"] == ["service-token"]


def test_legacy_service_token_auth_is_kept_in_child_arguments(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/isolated")
    monkeypatch.setattr(serve_cmd, "_check_cloudflared", lambda: True)
    monkeypatch.setattr(serve_cmd, "_get_snodo_api_key", lambda: "key")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {
        "hostname": "legacy.tunnel.snodo.dev", "tunnel_token": "token",
        "auth": ["service-token"],
    })
    monkeypatch.setattr(serve_cmd, "_choose_serve_port", lambda _: 8000)
    monkeypatch.setattr(serve_cmd, "_wait_for_server_bind", lambda _: False)
    process = MagicMock(returncode=1, stderr=None)
    commands = []
    monkeypatch.setattr(serve_cmd.subprocess, "Popen", lambda *a, **k: commands.append(a[0]) or process)
    monkeypatch.setattr(serve_cmd, "_terminate_process_group", lambda _: None)
    args = SimpleNamespace(protocol="protocol.yml", mode=None, transport="http", rotate=False,
                           delete=False, hostname=None, auth=None, port=8000, verbose=False)
    assert serve_cmd._run_tunnel(args, SimpleNamespace(initial_mode="default"), "protocol.yml") == 1
    assert commands and commands[0][commands[0].index("--auth") + 1] == "service-token"


def test_explicit_service_token_is_accepted(monkeypatch, capsys):
    from types import SimpleNamespace

    def forbidden(*_a, **_k):
        raise AssertionError("side effect occurred")

    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/isolated")
    monkeypatch.setattr(serve_cmd, "_check_cloudflared", lambda: True)
    args = SimpleNamespace(protocol="protocol.yml", mode=None, transport="http", rotate=False,
                           delete=False, hostname=None, auth=["service-token"], port=None, verbose=False)
    assert serve_cmd._run_tunnel(args, SimpleNamespace(initial_mode="default"), "protocol.yml") == 1
    assert "service-token" not in capsys.readouterr().err


def test_ws_first_run_banner_names_dispatch_endpoint(capsys):
    serve_cmd._print_first_run_info(
        "x-ws.snodo.dev", {"hostname": "x-ws.snodo.dev", "transport": "ws"}
    )
    output = capsys.readouterr().out
    assert "snodo cloud (Dispatch)" in output
    assert "x-ws.snodo.dev" in output
    assert "Connect your MCP client" not in output
    assert "https://x-ws.snodo.dev/mcp" not in output
    assert "mcp-auth.snodo.dev" not in output


def test_ws_repeat_run_banner_names_dispatch_endpoint(capsys):
    serve_cmd._print_tunnel_urls({"hostname": "x-ws.snodo.dev", "transport": "ws"})
    output = capsys.readouterr().out
    assert "snodo cloud (Dispatch)" in output
    assert "x-ws.snodo.dev" in output
    assert "Connect your MCP client" not in output
    assert "https://x-ws.snodo.dev/mcp" not in output
    assert "mcp-auth.snodo.dev" not in output


def test_banner_only_shows_url_and_oauth_server(capsys):
    serve_cmd._print_first_run_info(
        "x.tunnel.snodo.dev",
    )
    output = capsys.readouterr().out
    assert "https://x.tunnel.snodo.dev/mcp" in output
    assert "mcp-auth.snodo.dev" in output
    assert "CF-Access-Client" not in output


def test_repeat_run_banner_keeps_cloudflare_client_urls(capsys):
    serve_cmd._print_tunnel_urls({"hostname": "x.tunnel.snodo.dev"})
    output = capsys.readouterr().out
    assert "Connect your MCP client:" in output
    assert "OAuth: https://x.tunnel.snodo.dev/mcp" in output
    assert "OAuth auth server: https://mcp-auth.snodo.dev" in output


def test_help_names_values_and_any_semantics():
    app = typer.Typer()
    serve_cmd.register(app)
    result = CliRunner().invoke(app, ["serve", "--help"])
    # Rich colours help output when it detects CI (GITHUB_ACTIONS) and styles
    # "-" and "-verbose" separately, so match on the text without ANSI codes.
    out = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)

    assert result.exit_code == 0
    assert "oauth" in out
    assert "service-token" in out
    assert "--delete" in out and "--tunnel" in out
    assert "--verbose" in out


def test_mcp_server_arms_and_disarms_liveness_when_transport_exits(monkeypatch):
    from types import SimpleNamespace

    server = MagicMock()
    server.get_tools.return_value = ["tool"]
    mcp = MagicMock()
    mcp.settings = SimpleNamespace()
    mcp.run.side_effect = RuntimeError("transport stopped")
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    calls = []

    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_args, **_kwargs: mcp)
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {})
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: calls.append("install"))
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: calls.append("uninstall"))

    try:
        serve_cmd._run_server(
            SimpleNamespace(protocol="protocol.yml", mode=None, transport="stdio", port=None),
            protocol,
        )
    except RuntimeError as error:
        assert str(error) == "transport stopped"
    else:  # pragma: no cover
        raise AssertionError("transport exception was swallowed")
    assert calls == ["install", "uninstall"]


def test_serve_startup_prints_local_cloud_sync_notice(monkeypatch, capsys):
    from types import SimpleNamespace

    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MagicMock()
    mcp.settings = SimpleNamespace()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_a, **_k: mcp)
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {})
    monkeypatch.setattr("snodo.cli.commands.cloud_status.sync_issue_notice", lambda: "Cloud sync needs attention: old-session (1456 unsent, refused). Run `snodo cloud sync --all --force`.")
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: None)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: None)

    serve_cmd._run_server(
        SimpleNamespace(protocol="protocol.yml", mode=None, transport="stdio", port=None),
        protocol,
    )
    assert "old-session (1456 unsent, refused)" in capsys.readouterr().err


def test_tunnel_hostname_is_added_to_http_host_allowlist(monkeypatch):
    from types import SimpleNamespace

    from mcp.server.mcpserver import MCPServer

    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MCPServer("test")
    mcp.run = MagicMock()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "")
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_a, **_k: mcp)
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {
        "hostname": "safe.tunnel.snodo.dev", "auth": ["service-token"],
        "access_team_domain": "team.cloudflareaccess.com", "access_aud": "aud",
    })
    monkeypatch.setattr(serve_cmd, "_choose_serve_port", lambda _: 8080)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: None)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: None)

    serve_cmd._run_server(SimpleNamespace(
        protocol="protocol.yml", mode=None, transport="streamable-http", port=8080,
    ), protocol)
    run_kwargs = mcp.run.call_args.kwargs
    assert run_kwargs["host"] == "127.0.0.1"
    assert run_kwargs["transport_security"].enable_dns_rebinding_protection is True
    assert run_kwargs["transport_security"].allowed_hosts == [
        "localhost:8080", "127.0.0.1:8080", "[::1]:8080",
        "safe.tunnel.snodo.dev", "safe.tunnel.snodo.dev:8080",
    ]
    assert run_kwargs["transport_security"].allowed_origins == [
        "http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080",
        "https://safe.tunnel.snodo.dev",
    ]


def test_service_token_only_tunnel_skips_oauth_verifier(monkeypatch):
    from types import SimpleNamespace

    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MagicMock()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_a, **kwargs: (mcp, kwargs)[0])
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {
        "hostname": "legacy.tunnel.snodo.dev", "auth": ["service-token"],
        "access_team_domain": "team.cloudflareaccess.com", "access_aud": "aud",
    })
    monkeypatch.setattr(serve_cmd, "_choose_serve_port", lambda _: 8080)
    monkeypatch.setattr("snodo.infrastructure.jwks.JwksClient.fetch", lambda _: True)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: None)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: None)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "")
    seen = {}
    def build(_server, **kwargs):
        seen.update(kwargs)
        return mcp
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", build)
    serve_cmd._run_server(SimpleNamespace(
        protocol="protocol.yml", mode=None, transport="streamable-http", port=8080,
    ), protocol)
    assert "token_verifier" not in seen
    assert "auth_settings" not in seen


def test_service_token_request_is_accepted_by_serve_command(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(serve_cmd, "load_protocol", lambda _: object())
    monkeypatch.setattr(serve_cmd, "_run_tunnel", lambda *_: 0)
    args = SimpleNamespace(
        auth=["service-token"], protocol="unused.yml", tunnel=True,
        mcp_install=False, mcp_uninstall=False, mcp_uninstall_all=False,
        mcp_list=False, install=False, uninstall=False, uninstall_all=False,
    )
    assert serve_cmd.serve_command(args) == 0


def test_service_token_fields_persist_without_secret(tmp_path):
    config = {
        "hostname": "x.tunnel.snodo.dev", "tunnel_token": "t", "created_at": "now",
        "auth": ["service-token"], "client_id": "id", "client_secret": "once",
        "access_path": "mcp-st", "access_team_domain": "team.cloudflareaccess.com",
        "access_aud": "aud",
    }
    serve_cmd._save_tunnel_config(str(tmp_path), config)
    saved = serve_cmd._load_tunnel_config(str(tmp_path))
    assert saved["auth"] == ["service-token"]
    assert saved["client_id"] == "id" and saved["access_path"] == "mcp-st"
    assert "client_secret" not in saved
    assert "once" not in str(saved)
    from snodo.cli.commands.serve_tunnel_output import tunnel_secret_values
    assert "once" in tunnel_secret_values({**config, "client_secret": "once"}, "key")


def test_old_tunnel_config_still_loads(tmp_path):
    path = tmp_path / ".snodo"
    path.mkdir()
    (path / "tunnel.json").write_text('{"hostname":"old.tunnel.snodo.dev","tunnel_token":"old"}')
    assert serve_cmd._load_tunnel_config(str(tmp_path))["hostname"] == "old.tunnel.snodo.dev"


def test_non_tunnel_run_passes_arguments_to_real_mcp_server(monkeypatch):
    from types import SimpleNamespace
    from mcp.server.mcpserver import MCPServer

    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MCPServer("test")
    mcp.run = MagicMock()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "")
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_a, **_k: mcp)
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {})
    monkeypatch.setattr(serve_cmd, "_choose_serve_port", lambda _: 8123)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: None)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: None)

    serve_cmd._run_server(SimpleNamespace(
        protocol="protocol.yml", mode=None, transport="streamable-http", port=8123,
    ), protocol)

    kwargs = mcp.run.call_args.kwargs
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 8123
    assert kwargs["transport_security"].enable_dns_rebinding_protection is True


def test_ws_public_url_banner_tracks_first_and_changed_alias(capsys):
    config = {
        "hostname": "x-ws.snodo.dev", "transport": "ws",
        "public_hostname": "new-pub.snodo.dev",
    }
    serve_cmd._print_first_run_info(config["hostname"], config, public_url=True)
    output = capsys.readouterr().out
    assert "https://new-pub.snodo.dev/mcp" in output
    assert "outside clients" in output
    assert "new public URL was issued" not in output
    assert config["last_printed_public_hostname"] == "new-pub.snodo.dev"

    config["public_hostname"] = "changed-pub.snodo.dev"
    serve_cmd._print_tunnel_urls(config, public_url=True)
    output = capsys.readouterr().out
    assert "new public URL was issued" in output
    assert "MCP connections using new-pub.snodo.dev must be updated" in output
    assert "https://new-pub.snodo.dev/mcp" in output
    assert "https://changed-pub.snodo.dev/mcp" in output
    assert config["last_printed_public_hostname"] == "changed-pub.snodo.dev"


def test_ws_public_url_repeat_and_no_flag(capsys):
    config = {
        "hostname": "x-ws.snodo.dev", "transport": "ws",
        "public_hostname": "same-pub.snodo.dev",
        "last_printed_public_hostname": "same-pub.snodo.dev",
    }
    serve_cmd._print_tunnel_urls(config, public_url=True)
    output = capsys.readouterr().out
    assert "https://same-pub.snodo.dev/mcp" in output
    assert "new public URL was issued" not in output
    assert config["last_printed_public_hostname"] == "same-pub.snodo.dev"

    serve_cmd._print_tunnel_urls(config)
    output = capsys.readouterr().out
    assert "same-pub.snodo.dev" not in output
    assert config["last_printed_public_hostname"] == "same-pub.snodo.dev"
    assert serve_cmd._warn_if_unservable_hostname("same-pub.snodo.dev") is False


def test_ws_public_hostname_is_allowed_and_registered(monkeypatch):
    from types import SimpleNamespace

    from mcp.server.mcpserver import MCPServer

    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MCPServer("test")
    mcp.run = MagicMock()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "")
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_a, **_k: mcp)
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {
        "hostname": "private-ws.snodo.dev", "transport": "ws", "org_id": "org-1",
        "public_hostname": "public-pub.snodo.dev",
    })
    monkeypatch.setattr(serve_cmd, "_choose_serve_port", lambda _: 8080)
    monkeypatch.setattr("snodo.infrastructure.jwks.JwksClient.fetch", lambda _: True)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: None)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: None)
    recorded = {}

    def record(*args, **kwargs):
        recorded.update(kwargs)
        return {}

    monkeypatch.setattr("snodo.infrastructure.serve_registry.record_serve_process", record)
    monkeypatch.setattr("snodo.infrastructure.serve_registry.remove_serve_process", lambda _: None)

    serve_cmd._run_server(SimpleNamespace(
        protocol="protocol.yml", mode=None, transport="streamable-http", port=8080,
    ), protocol)

    security = mcp.run.call_args.kwargs["transport_security"]
    assert "public-pub.snodo.dev" in security.allowed_hosts
    assert "public-pub.snodo.dev:8080" in security.allowed_hosts
    assert "https://public-pub.snodo.dev" in security.allowed_origins
    assert recorded["public_hostname"] == "public-pub.snodo.dev"


def test_ws_without_public_hostname_keeps_private_host_allowlist(monkeypatch):
    from types import SimpleNamespace

    from mcp.server.mcpserver import MCPServer

    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MCPServer("test")
    mcp.run = MagicMock()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "")
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_a, **_k: mcp)
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {
        "hostname": "private-ws.snodo.dev", "transport": "ws",
    })
    monkeypatch.setattr(serve_cmd, "_choose_serve_port", lambda _: 8080)
    monkeypatch.setattr("snodo.infrastructure.jwks.JwksClient.fetch", lambda _: True)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.install", lambda: None)
    monkeypatch.setattr("snodo.infrastructure.cloud_liveness.uninstall", lambda: None)
    recorded = {}

    def record(*args, **kwargs):
        recorded.update(kwargs)
        return {}

    monkeypatch.setattr("snodo.infrastructure.serve_registry.record_serve_process", record)
    monkeypatch.setattr("snodo.infrastructure.serve_registry.remove_serve_process", lambda _: None)

    serve_cmd._run_server(SimpleNamespace(
        protocol="protocol.yml", mode=None, transport="streamable-http", port=8080,
    ), protocol)

    security = mcp.run.call_args.kwargs["transport_security"]
    assert security.allowed_hosts == [
        "localhost:8080", "127.0.0.1:8080", "[::1]:8080",
        "private-ws.snodo.dev", "private-ws.snodo.dev:8080",
    ]
    assert security.allowed_origins == [
        "http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080",
        "https://private-ws.snodo.dev",
    ]
    assert recorded["public_hostname"] is None

def test_serve_stops_with_error_when_signin_keys_cannot_load(monkeypatch, capsys):
    from types import SimpleNamespace

    server = MagicMock()
    server.get_tools.return_value = []
    mcp = MagicMock()
    protocol = SimpleNamespace(protocol_id="test", get_mode=lambda _: True)
    monkeypatch.setattr("snodo.mcp.server.ProtocolMCPServer", lambda **_: server)
    monkeypatch.setattr("snodo.mcp.transport.build_fastmcp_server", lambda *_a, **_k: mcp)
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: "/project")
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {
        "hostname": "private-ws.snodo.dev", "transport": "ws", "org_id": "org-1",
    })
    monkeypatch.setattr("snodo.infrastructure.jwks.JwksClient.fetch", lambda _: False)

    status = serve_cmd._run_server(SimpleNamespace(
        protocol="protocol.yml", mode=None, transport="streamable-http", port=8080,
    ), protocol)

    assert status == 1
    assert "Error: OAuth 2.1 required for managed tunnels; could not load JWKS" in capsys.readouterr().err
    assert not mcp.run.called
