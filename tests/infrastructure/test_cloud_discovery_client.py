"""Tests for the credential-free cloud discovery fetch."""

import httpx
import pytest

from snodo.infrastructure.cloud_discovery_client import CloudDiscoveryError, fetch_cloud_discovery
from snodo.version import __version__


@pytest.mark.parametrize("base", ["https://cloud.example/deploy", "https://cloud.example/deploy/"])
def test_fetch_document(base):
    def handle(request):
        assert str(request.url) == "https://cloud.example/deploy/.well-known/snodo-configuration"
        assert request.method == "GET"
        assert request.content == b""
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        assert request.headers["accept"] == "application/json"
        assert request.headers["user-agent"] == f"snodo/{__version__}"
        assert request.extensions["timeout"]["read"] == 10.0
        return httpx.Response(200, json={"anything": [1, 2]})

    assert fetch_cloud_discovery(base, transport=httpx.MockTransport(handle)) == {"anything": [1, 2]}


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(404, text="secret body"), "not found"),
        (httpx.Response(500, text="secret body"), "HTTP 500"),
        (httpx.Response(200, text="secret body"), "JSON object"),
        (httpx.Response(200, json=["secret body"]), "JSON object"),
        (httpx.Response(200, content=b"x" * (64 * 1024 + 1)), "64 KiB"),
        (httpx.Response(302, headers={"Location": "https://other.example/secret"}), "HTTP 302"),
    ],
)
def test_safe_response_errors(response, message):
    calls = []

    def handle(request):
        calls.append(request)
        return response

    with pytest.raises(CloudDiscoveryError, match=message) as exc:
        fetch_cloud_discovery("https://cloud.example", transport=httpx.MockTransport(handle))
    assert len(calls) == 1
    assert "secret" not in str(exc.value)
    assert "https://" not in str(exc.value)


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
def test_safe_network_errors(error):
    def handle(request):
        raise error("secret body https://cloud.example", request=request)

    with pytest.raises(CloudDiscoveryError, match="network error or timeout") as exc:
        fetch_cloud_discovery("https://cloud.example", transport=httpx.MockTransport(handle))
    assert "secret" not in str(exc.value)
    assert "https://" not in str(exc.value)


def test_exact_size_limit():
    body = b'{"value":"' + b'x' * (64 * 1024 - 12) + b'"}'
    assert len(body) == 64 * 1024
    result = fetch_cloud_discovery("https://cloud.example/", transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body)))
    assert len(result["value"]) == 64 * 1024 - 12


def test_credentials_in_url_are_refused():
    with pytest.raises(CloudDiscoveryError, match="credentials"):
        fetch_cloud_discovery("https://user:secret@cloud.example")
