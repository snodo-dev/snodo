"""Tests for finding a provider's Jev decision endpoint."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
import yaml
from snodo.config import ConfigManager, ProviderConfig
from snodo.decision_endpoint import (
    DecisionEndpoint,
    DecisionEndpointError,
    resolve_decision_endpoint,
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    return tmp_path


def _write(home, config):
    (home / "config.yml").write_text(yaml.safe_dump(config), encoding="utf-8")


def _provider_config(base_url="", decision_url="", api_key="secret-key", **extra):
    provider = {"api_key": api_key, "base_url": base_url}
    if decision_url:
        provider["decision_url"] = decision_url
    provider.update(extra)
    return {"providers": {"custom": provider}}


def test_provider_config_decision_url_is_optional_and_empty_by_default():
    assert ProviderConfig().decision_url == ""


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://api.typesafe.ai", "https://api.typesafe.ai/v1/systemone"),
        ("https://api.typesafe.ai/", "https://api.typesafe.ai/v1/systemone"),
        ("https://api.typesafe.ai///", "https://api.typesafe.ai/v1/systemone"),
        ("https://openrouter.ai/api/v1", "https://openrouter.ai/api/v1/systemone"),
        ("https://openrouter.ai/api/v1/", "https://openrouter.ai/api/v1/systemone"),
        ("https://models.snodo.dev/v1/", "https://models.snodo.dev/v1/systemone"),
        ("http://localhost:11434/v1/", "http://localhost:11434/v1/systemone"),
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080/v1/systemone"),
        ("http://[::1]:8080/v1", "http://[::1]:8080/v1/systemone"),
    ],
)
def test_address_from_base_url(home, base_url, expected):
    _write(home, _provider_config(base_url=base_url))
    endpoint = resolve_decision_endpoint("custom/jev-latest")
    assert endpoint.address == expected
    assert endpoint.model == "jev-latest"


def test_decision_url_wins_and_trailing_slashes_do_not_matter(home):
    decision = "https://opencode.ai/inference/go/systemone/v1/systemone"
    _write(
        home,
        _provider_config(
            base_url="https://opencode.ai/zen/go/v1",
            decision_url=decision + "/",
        ),
    )
    endpoint = resolve_decision_endpoint("custom/jev-1.16")
    assert endpoint.address == decision
    assert endpoint.url == decision


def test_snodo_cloud_uses_cloud_credential_and_model_id_with_slashes(home):
    _write(home, {"cloud": {"api_key": "cloud-credential"}})
    endpoint = resolve_decision_endpoint("snodo-cloud/anthropic/claude-sonnet")
    assert endpoint.address == "https://models.snodo.dev/v1/systemone"
    assert endpoint.model == "anthropic/claude-sonnet"
    assert endpoint.key == "cloud-credential"
    assert endpoint.extra_headers == {}


def test_custom_provider_keeps_extra_headers_and_model_id_with_slashes(home):
    _write(
        home,
        _provider_config(
            base_url="https://gateway.example/v1",
            api_key="provider-key",
            extra_headers={"X-Session": "session-value"},
        ),
    )
    endpoint = resolve_decision_endpoint("custom/team/model:tag")
    assert endpoint.model == "team/model:tag"
    assert endpoint.key == "provider-key"
    assert endpoint.extra_headers == {"X-Session": "session-value"}


def test_unknown_provider_raises_and_names_provider(home):
    _write(home, {})
    with pytest.raises(DecisionEndpointError) as error:
        resolve_decision_endpoint("missing/model")
    assert "missing" in str(error.value)


def test_provider_without_address_raises_and_names_provider(home):
    _write(
        home,
        {
            "providers": {
                "no-address": {
                    "api_key": "provider-secret-key",
                    "extra_headers": {"X-Secret": "header-secret-value"},
                }
            }
        },
    )
    with pytest.raises(DecisionEndpointError) as error:
        resolve_decision_endpoint("no-address/model")
    message = str(error.value)
    assert "no-address" in message
    assert "provider-secret-key" not in message
    assert "header-secret-value" not in message


def test_provider_without_key_raises_and_names_provider(home):
    _write(
        home,
        {
            "providers": {
                "no-key": {
                    "base_url": "https://api.typesafe.ai",
                    "extra_headers": {"X-Secret": "header-secret-value"},
                }
            }
        },
    )
    with pytest.raises(DecisionEndpointError) as error:
        resolve_decision_endpoint("no-key/model")
    message = str(error.value)
    assert "no-key" in message
    assert "header-secret-value" not in message


def test_oauth_provider_raises_and_names_provider(home):
    _write(
        home,
        {
            "providers": {
                "chatgpt": {
                    "auth": "chatgpt-oauth",
                    "base_url": "https://opencode.ai/zen/go/v1",
                    "extra_headers": {"X-Secret": "header-secret-value"},
                }
            }
        },
    )
    with pytest.raises(DecisionEndpointError) as error:
        resolve_decision_endpoint("chatgpt/model")
    message = str(error.value)
    assert "chatgpt" in message
    assert "header-secret-value" not in message


@pytest.mark.parametrize(
    "address",
    [
        "http://example.com/v1/systemone",
        "http://localhost.example.com/v1/systemone",
        "https://user:password@example.com/v1/systemone",
        "https://user@example.com/v1/systemone",
        "https://example.com/v1/systemone?key=value",
        "https://example.com/v1/systemone#fragment",
        "ftp://example.com/v1/systemone",
        "https:///v1/systemone",
        "https://example.com:notaport/v1/systemone",
        "https://example.com/bad path",
    ],
)
def test_refused_addresses(home, address):
    _write(
        home,
        _provider_config(
            decision_url=address,
            api_key="provider-secret-key",
            extra_headers={"X-Secret": "header-secret-value"},
        ),
    )
    with pytest.raises(DecisionEndpointError) as error:
        resolve_decision_endpoint("custom/model")
    message = str(error.value)
    assert "custom" in message
    assert "provider-secret-key" not in message
    assert "header-secret-value" not in message
    assert "password" not in message


def test_refused_base_address_is_rejected_too(home):
    _write(home, _provider_config(base_url="http://example.com/v1"))
    with pytest.raises(DecisionEndpointError) as error:
        resolve_decision_endpoint("custom/model")
    assert "custom" in str(error.value)


def test_endpoint_is_frozen_and_repr_hides_key_and_header_values(home):
    _write(
        home,
        _provider_config(
            base_url="https://api.typesafe.ai",
            api_key="super-secret-key",
            extra_headers={
                "X-Secret": "header-secret-value",
                "Authorization": "Bearer another-secret",
            },
        ),
    )
    endpoint = resolve_decision_endpoint("custom/jev-latest")
    assert isinstance(endpoint, DecisionEndpoint)
    text = repr(endpoint)
    for secret in ("super-secret-key", "header-secret-value", "another-secret"):
        assert secret not in text
        assert secret not in str(endpoint)
    with pytest.raises(FrozenInstanceError):
        endpoint.key = "other"


def test_config_with_decision_url_passes_strict_validation(tmp_path, monkeypatch):
    from snodo.config_validation import _UserConfig, validate_config_text

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    text = (
        "providers:\n"
        "  ocgo:\n"
        "    api_key_env: OCGO_API_KEY\n"
        "    base_url: https://opencode.ai/zen/go/v1\n"
        "    decision_url: https://opencode.ai/inference/go/systemone/v1/systemone\n"
    )
    assert validate_config_text(text) == []
    parsed = _UserConfig.model_validate(yaml.safe_load(text))
    assert parsed.providers["ocgo"].decision_url == (
        "https://opencode.ai/inference/go/systemone/v1/systemone"
    )
    manager = ConfigManager()
    manager.config_path.write_text(text, encoding="utf-8")
    assert manager.get_providers()["ocgo"].decision_url == (
        "https://opencode.ai/inference/go/systemone/v1/systemone"
    )
