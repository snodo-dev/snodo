import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from snodo.infrastructure.cloud_oauth_client import (
    CloudOAuthClient,
    CloudOAuthError,
    pkce_challenge,
)


def _transport(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _metadata():
    return {
        "issuer": "https://auth.example.test",
        "authorization_endpoint": "https://auth.example.test/authorize",
        "token_endpoint": "https://auth.example.test/token",
        "registration_endpoint": "https://auth.example.test/register",
        "jwks_uri": "https://auth.example.test/jwks",
    }


def test_discovery_validates_required_https_endpoints():
    for payload, message in [
        ({**_metadata(), "jwks_uri": None}, "missing required endpoint"),
        ({**_metadata(), "token_endpoint": "http://bad.test/token"}, "must use HTTPS"),
    ]:
        client = CloudOAuthClient(http_client=_transport(lambda request, p=payload: httpx.Response(200, json=p)))
        with pytest.raises(CloudOAuthError, match=message):
            client.discover()



def _client_for_metadata(url, payload, requests):
    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=payload)

    return CloudOAuthClient(
        {"cloud": {"oauth_metadata_url": url}}, http_client=_transport(handler),
    )


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
@pytest.mark.parametrize("metadata_scheme", ["http", "https"])
def test_loopback_discovery_accepts_loopback_http(host, metadata_scheme):
    base = f"http://{host}:44551"
    payload = {name: value.replace("https://auth.example.test", base) for name, value in _metadata().items()}
    payload["revocation_endpoint"] = f"{base}/revoke"
    requests = []
    client = _client_for_metadata(f"{metadata_scheme}://{host}:44551/metadata", payload, requests)
    metadata = client.discover()
    assert metadata.issuer == base
    assert metadata.token_endpoint == f"{base}/token"
    assert metadata.revocation_endpoint == f"{base}/revoke"
    assert len(requests) == 1


@pytest.mark.parametrize("url", [
    "http://remote.example.test/metadata",
    "http://localhost.example.com/metadata",
    "http://localhost@example.com/metadata",
    "http://127.0.0.1.example.com/metadata",
])
def test_insecure_metadata_addresses_are_rejected_without_disclosure(url):
    requests = []
    client = _client_for_metadata(url, _metadata(), requests)
    with pytest.raises(CloudOAuthError, match="OAuth metadata URL must use HTTPS") as exc:
        client.discover()
    assert url not in str(exc.value)
    assert not requests


@pytest.mark.parametrize("metadata_url,bad_url", [
    ("https://remote.example.test/metadata", "http://localhost:44551/token"),
    ("http://localhost:44551/metadata", "http://remote.example.test/token"),
    ("http://localhost:44551/metadata", "http://localhost.example.com/token"),
    ("http://localhost:44551/metadata", "http://localhost@example.com/token"),
    ("http://localhost:44551/metadata", "http://127.0.0.1.example.com/token"),
])
@pytest.mark.parametrize("field", ["authorization_endpoint", "token_endpoint", "registration_endpoint", "jwks_uri", "issuer"])
def test_insecure_advertised_urls_are_rejected_without_disclosure(metadata_url, bad_url, field):
    requests = []
    client = _client_for_metadata(metadata_url, {**_metadata(), field: bad_url}, requests)
    with pytest.raises(CloudOAuthError, match=field if field != "issuer" else "issuer") as exc:
        client.discover()
    assert bad_url not in str(exc.value)
    assert len(requests) == 1


def test_insecure_revocation_endpoint_is_ignored():
    requests = []
    client = _client_for_metadata(
        "https://remote.example.test/metadata",
        {**_metadata(), "revocation_endpoint": "http://localhost/revoke"}, requests,
    )
    assert client.discover().revocation_endpoint is None
    assert len(requests) == 1


def test_remote_https_discovery():
    requests = []
    client = _client_for_metadata("https://remote.example.test/metadata", _metadata(), requests)
    assert client.discover().issuer == _metadata()["issuer"]
    assert len(requests) == 1


def test_register_pkce_authorize_exchange_and_refresh():
    requests = []

    def handler(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=_metadata())
        if request.url.path.endswith("register"):
            return httpx.Response(201, json={"client_id": "client-1"})
        return httpx.Response(200, json={"access_token": "secret-access", "refresh_token": "secret-refresh"})

    client = CloudOAuthClient(http_client=_transport(handler), hostname="host-a")
    client.metadata = None
    assert pkce_challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    client_id = client.register_client()
    assert client_id == "client-1"
    assert '"client_name":"snodo CLI (host-a)"' in requests[-1].read().decode()
    body = requests[-1].read().decode()
    assert 'http://localhost:*' in body
    assert 'https://auth.example.test/cli/code' in body
    assert requests[-1].headers["User-Agent"] == "snodo/0.19.3"
    assert requests[-1].headers["X-Snodo-Device"] == "host-a"
    verifier = "a" * 43
    url = client.authorization_url(client_id, "http://localhost:1234/callback", verifier, "state-1")
    query = parse_qs(urlsplit(url).query)
    assert query == {
        "response_type": ["code"], "client_id": ["client-1"],
        "redirect_uri": ["http://localhost:1234/callback"], "scope": ["cli"],
        "state": ["state-1"], "code_challenge": [pkce_challenge(verifier)],
        "code_challenge_method": ["S256"],
    }
    assert client.exchange_code(client_id, "authorization-secret", "http://localhost:1234/callback", verifier)["access_token"] == "secret-access"
    assert client.refresh(client_id, "refresh-secret")["refresh_token"] == "secret-refresh"
    assert "authorization-secret" in requests[-2].read().decode()


@pytest.mark.parametrize("status", [400, 500])
def test_oauth_errors_do_not_disclose_tokens(status):
    secret = "do-not-leak-this-token"

    def handler(request):
        return httpx.Response(status, text=f"invalid token: {secret}")

    client = CloudOAuthClient(http_client=_transport(handler))
    client.metadata = type("Metadata", (), {"token_endpoint": "https://auth.test/token"})()
    with pytest.raises(CloudOAuthError) as exc:
        client.refresh("client", secret)
    assert secret not in str(exc.value)


def test_network_failure_is_safe():
    client = CloudOAuthClient(http_client=_transport(lambda request: (_ for _ in ()).throw(OSError("secret-value"))))
    with pytest.raises(CloudOAuthError) as exc:
        client.discover()
    assert "secret-value" not in str(exc.value)


@pytest.mark.parametrize("endpoint,expected", [
    ("https://mcp-auth.snodo.dev/authorize?foo=bar", "https://mcp-auth.snodo.dev/cli/code"),
    ("http://localhost:44551/nested/authorize?foo=bar#fragment", "http://localhost:44551/cli/code"),
    ("http://[::1]:44551/authorize", "http://[::1]:44551/cli/code"),
])
def test_code_redirect_and_registration_use_discovered_origin(endpoint, expected):
    requests = []
    payload = {**_metadata(), "authorization_endpoint": endpoint}

    def handler(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=payload)
        return httpx.Response(201, json={"client_id": "client-1"})

    client = CloudOAuthClient(
        {"cloud": {"oauth_metadata_url": "http://localhost:44551/metadata"}},
        http_client=_transport(handler),
    )
    client.discover()
    assert client.code_redirect_uri() == expected
    assert len(requests) == 1
    client.register_client()
    assert json.loads(requests[-1].read())["redirect_uris"] == ["http://localhost:*", expected]
    client.register_client("http://localhost:1234/callback")
    assert json.loads(requests[-1].read())["redirect_uris"] == ["http://localhost:1234/callback"]


def test_code_redirect_requires_discovery_without_request():
    requests = []
    client = _client_for_metadata("https://remote.example.test/metadata", _metadata(), requests)
    with pytest.raises(CloudOAuthError, match="not discovered yet"):
        client.code_redirect_uri()
    assert not requests
