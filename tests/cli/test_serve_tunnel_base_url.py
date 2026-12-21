"""Tunnel requests use only the endpoint resolved for this deployment."""

from unittest.mock import patch

import httpx
import pytest

from snodo.cli.commands import serve_cmd
from snodo.cli.commands.serve_tunnel_url import get_cloud_tunnel_api_url
from snodo.config import ConfigManager, DEFAULT_TUNNEL_API_URL


@pytest.mark.parametrize("operation", ["provision", "delete"])
def test_custom_deployment_without_tunnel_url_refuses_before_http(operation):
    requests = []
    config = {"cloud": {"base_url": "https://cloud.custom.test"}}

    def request(*args, **kwargs):
        requests.append((args, kwargs))
        raise AssertionError("HTTP must not be called")

    with patch.object(ConfigManager, "load", return_value=config), \
         patch.object(httpx, "post", side_effect=request), \
         patch.object(httpx, "delete", side_effect=request):
        with pytest.raises(serve_cmd.TunnelAPIError) as exc:
            if operation == "provision":
                serve_cmd._provision_tunnel("secret", "project", "all", "abc123", "1")
            else:
                serve_cmd._deprovision_tunnel("secret", "project-tunnel.snodo.dev")

    assert "no tunnel service configured" in str(exc.value)
    assert "snodo serve --tunnel" in str(exc.value)
    assert "not available" in str(exc.value)
    assert "cloud.tunnel_api_url" in str(exc.value)
    assert "snodo cloud discover <url>" in str(exc.value)
    assert "https://" not in str(exc.value)
    assert "secret" not in str(exc.value)
    assert "snodo cloud set-base-url --tunnel-api-url <url>" in str(exc.value)
    assert requests == []


def test_missing_tunnel_url_raises_value_error():
    config = {"cloud": {"base_url": "https://cloud.custom.test"}}
    with patch.object(ConfigManager, "load", return_value=config):
        with pytest.raises(ValueError, match="no tunnel service configured"):
            get_cloud_tunnel_api_url()


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"cloud": {"base_url": "https://cloud.custom.test", "tunnel_api_url": "https://tunnel.custom.test/"}}, "https://tunnel.custom.test"),
        ({}, DEFAULT_TUNNEL_API_URL),
    ],
)
@pytest.mark.parametrize("operation", ["provision", "delete"])
def test_tunnel_request_uses_resolved_url(config, expected, operation):
    called = []

    def response(url, **kwargs):
        called.append(url)
        return httpx.Response(200, json={"hostname": "project-tunnel.snodo.dev", "tunnel_token": "token"})

    with patch.object(ConfigManager, "load", return_value=config), \
         patch.object(httpx, "post", side_effect=response), \
         patch.object(httpx, "delete", side_effect=response):
        if operation == "provision":
            serve_cmd._provision_tunnel("secret", "project", "all", "abc123", "1")
            path = "/tunnel/provision"
        else:
            serve_cmd._deprovision_tunnel("secret", "project-tunnel.snodo.dev")
            path = "/tunnel/project-tunnel.snodo.dev"

    assert called == [f"{expected}{path}"]
