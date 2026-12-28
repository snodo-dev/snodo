"""Tests for the read-only cloud shared-config client."""

from dataclasses import FrozenInstanceError

import httpx
import pytest

from snodo.infrastructure.cloud_config_client import CloudConfigError, SharedConfig, fetch_shared_config
from snodo.version import __version__

ADDRESS = "https://app.snodo.dev/v1/config"
TOKEN = "secret-access-token"
SECRET_BODY = "secret response body https://private.example"


def envelope(**overrides):
    config = {
        "name": "default",
        "is_default": True,
        "schema_version": 1,
        "updated_at": "2026-01-02T03:04:05Z",
        "document": {"model": "gpt-5", "nested": {"items": [1, 2]}},
    }
    config.update(overrides)
    return {"config": config}


@pytest.mark.parametrize("address", [ADDRESS, ADDRESS + "/"])
def test_fetch_default_config_and_headers(address):
    def handle(request):
        assert str(request.url) == "https://app.snodo.dev/v1/config/default"
        assert request.method == "GET"
        assert request.content == b""
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert request.headers["accept"] == "application/json"
        assert request.headers["user-agent"] == f"snodo/{__version__}"
        assert "cookie" not in request.headers
        assert request.extensions["timeout"]["read"] == 10.0
        return httpx.Response(200, json=envelope())

    result = fetch_shared_config(address, TOKEN, transport=httpx.MockTransport(handle))

    assert isinstance(result, SharedConfig)
    assert result.name == "default"
    assert result.is_default is True
    assert result.updated_at == "2026-01-02T03:04:05Z"
    assert result.document == {"model": "gpt-5", "nested": {"items": [1, 2]}}
    assert TOKEN not in repr(result)
    assert TOKEN not in repr(result.__dict__)


def test_fetch_named_config():
    def handle(request):
        assert str(request.url) == "https://app.snodo.dev/v1/config/team%2Fname"
        assert request.url.raw_path == b"/v1/config/team%2Fname"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        return httpx.Response(
            200,
            json=envelope(name="team/name", is_default=False, updated_at="2026-02-03T04:05:06Z", document={"a": 1}),
        )

    result = fetch_shared_config(ADDRESS, TOKEN, "team/name", transport=httpx.MockTransport(handle))

    assert result.name == "team/name"
    assert result.is_default is False
    assert result.updated_at == "2026-02-03T04:05:06Z"
    assert result.document == {"a": 1}


@pytest.mark.parametrize(
    ("name", "escaped"),
    [
        ("a/b", "a%2Fb"),
        ("a?b", "a%3Fb"),
        ("..", "%2E%2E"),
        ("a.b", "a%2Eb"),
        ("with space", "with%20space"),
        ("a#b", "a%23b"),
        ("a%2Fb", "a%252Fb"),
        ("café", "caf%C3%A9"),
    ],
)
def test_name_is_fully_escaped(name, escaped):
    def handle(request):
        assert str(request.url) == f"https://app.snodo.dev/v1/config/{escaped}"
        assert request.url.raw_path.decode() == f"/v1/config/{escaped}"
        return httpx.Response(200, json=envelope(name=name, is_default=False))

    result = fetch_shared_config(ADDRESS, TOKEN, name, transport=httpx.MockTransport(handle))
    assert result.name == name


def test_empty_name_is_refused_before_any_request():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json=envelope())

    with pytest.raises(CloudConfigError, match="name must not be empty") as exc:
        fetch_shared_config(ADDRESS, TOKEN, "", transport=httpx.MockTransport(handle))
    assert not calls
    assert TOKEN not in str(exc.value)


def test_frozen_result_object():
    result = fetch_shared_config(
        ADDRESS,
        TOKEN,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=envelope())),
    )
    with pytest.raises(FrozenInstanceError):
        result.name = "changed"


def test_missing_token_is_refused_before_any_request():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json=envelope())

    with pytest.raises(CloudConfigError, match="snodo cloud login") as exc:
        fetch_shared_config(ADDRESS, "", transport=httpx.MockTransport(handle))
    assert not calls
    assert "https://" not in str(exc.value)


def test_credentials_in_address_are_refused():
    with pytest.raises(CloudConfigError, match="credentials") as exc:
        fetch_shared_config("https://user:secret@app.snodo.dev/v1/config", TOKEN)
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize(
    ("status", "params", "message"),
    [
        (401, {}, "snodo cloud login"),
        (403, {}, "snodo cloud login"),
        (404, {}, "default"),
        (404, {"name": "team-config"}, "team-config"),
        (500, {}, "HTTP 500"),
        (204, {}, "HTTP 204"),
    ],
)
def test_status_errors_are_safe(status, params, message):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(status, text=SECRET_BODY)

    with pytest.raises(CloudConfigError, match=message) as exc:
        fetch_shared_config(
            ADDRESS, TOKEN, params.get("name"), transport=httpx.MockTransport(handle)
        )
    assert len(calls) == 1
    text = str(exc.value)
    assert TOKEN not in text
    assert "secret" not in text
    assert "https://" not in text


def test_404_never_leaks_token_even_if_name_contains_it():
    def handle(request):
        return httpx.Response(404, text=SECRET_BODY)

    with pytest.raises(CloudConfigError, match="redacted") as exc:
        fetch_shared_config(
            ADDRESS, TOKEN, f"config-{TOKEN}", transport=httpx.MockTransport(handle)
        )
    assert TOKEN not in str(exc.value)


def test_redirect_is_refused_without_following():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(302, headers={"Location": "https://other.example/secret"})

    with pytest.raises(CloudConfigError, match="redirect refused: HTTP 302") as exc:
        fetch_shared_config(ADDRESS, TOKEN, transport=httpx.MockTransport(handle))
    assert len(calls) == 1
    text = str(exc.value)
    assert TOKEN not in text
    assert "secret" not in text
    assert "other.example" not in text


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError])
def test_network_errors_are_safe(error):
    def handle(request):
        raise error(f"secret body https://cloud.example {TOKEN}", request=request)

    with pytest.raises(CloudConfigError, match="network error or timeout") as exc:
        fetch_shared_config(ADDRESS, TOKEN, transport=httpx.MockTransport(handle))
    text = str(exc.value)
    assert TOKEN not in text
    assert "secret" not in text
    assert "https://" not in text


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(200, text=SECRET_BODY), "not valid JSON"),
        (httpx.Response(200, json=["secret body"]), "not a JSON object"),
        (httpx.Response(200, json={"config": "secret"}), "missing the config object"),
        (httpx.Response(200, json={"config": {}}), "missing document"),
        (httpx.Response(200, json={"config": {"document": None}}), "document is not a JSON object"),
        (httpx.Response(200, json={"config": {"document": ["secret"]}}), "document is not a JSON object"),
        (httpx.Response(200, json={"config": {"document": "secret"}}), "document is not a JSON object"),
    ],
)
def test_malformed_responses_are_safe(response, message):
    def handle(request):
        return response

    with pytest.raises(CloudConfigError, match=message) as exc:
        fetch_shared_config(ADDRESS, TOKEN, transport=httpx.MockTransport(handle))
    text = str(exc.value)
    assert TOKEN not in text
    assert "secret" not in text


def test_unknown_fields_are_ignored():
    payload = {
        **envelope(extra_config_field={"ignored": True}),
        "extra_top_level": {"ignored": True},
    }
    payload["config"]["document"] = {"setting": True, "unknown_nested": [1]}
    result = fetch_shared_config(
        ADDRESS,
        TOKEN,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)),
    )
    assert result.document == {"setting": True, "unknown_nested": [1]}


def test_exact_size_limit_is_accepted():
    prefix = b'{"config":{"document":{"value":"'
    suffix = b'"}}}'
    padding = 1024 * 1024 - len(prefix) - len(suffix)
    body = prefix + b"x" * padding + suffix
    assert len(body) == 1024 * 1024
    result = fetch_shared_config(
        ADDRESS,
        TOKEN,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body)),
    )
    assert len(result.document["value"]) == padding


def test_response_over_size_limit_is_refused():
    prefix = b'{"config":{"document":{"value":"'
    suffix = b'"}}}'
    padding = 1024 * 1024 - len(prefix) - len(suffix) + 1
    body = prefix + b"x" * padding + suffix
    assert len(body) == 1024 * 1024 + 1

    with pytest.raises(CloudConfigError, match="exceeds 1 MiB") as exc:
        fetch_shared_config(
            ADDRESS,
            TOKEN,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body)),
        )
    assert TOKEN not in str(exc.value)


def test_response_is_bounded_while_streaming():
    class OversizedStream(httpx.SyncByteStream):
        def __iter__(self):
            while True:
                yield b"x" * 65536

    def handle(request):
        return httpx.Response(200, stream=OversizedStream())

    with pytest.raises(CloudConfigError, match="exceeds 1 MiB"):
        fetch_shared_config(ADDRESS, TOKEN, transport=httpx.MockTransport(handle))


def test_environment_proxies_are_ignored(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:9999")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:9999")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:9999")

    def handle(request):
        assert request.url.host == "app.snodo.dev"
        return httpx.Response(200, json=envelope())

    result = fetch_shared_config(ADDRESS, TOKEN, transport=httpx.MockTransport(handle))
    assert result.name == "default"
