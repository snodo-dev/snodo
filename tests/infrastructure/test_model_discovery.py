"""Tests for model discovery (infrastructure/model_discovery.py).

All HTTP calls mocked — no live network.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from snodo.config import ConfigError, ConfigManager
from snodo.infrastructure.config import ProviderConfig
from snodo.infrastructure.model_discovery import (
    _CACHE_TTL_SECONDS,
    _discover_anthropic,
    _discover_google,
    _discover_openrouter,
    _discover_openai_compatible,
    _read_cache,
    _resolve_api_key,
    _write_cache,
    discover_models,
)

# === Fixtures ===

@pytest.fixture
def anthropic_cfg():
    return ProviderConfig(
        api_key_env="ANTHROPIC_API_KEY",
        models_endpoint="https://api.anthropic.com/v1/models",
    )


@pytest.fixture
def openrouter_cfg():
    return ProviderConfig(
        api_key_env="OPENROUTER_API_KEY",
        models_endpoint="https://openrouter.ai/api/v1/models",
    )


@pytest.fixture
def google_cfg():
    return ProviderConfig(
        api_key_env="GEMINI_API_KEY",
        models_endpoint="https://generativelanguage.googleapis.com/v1beta/models",
    )


@pytest.fixture
def temp_cache_dir(monkeypatch):
    """Use a temp directory for model cache."""
    d = tempfile.mkdtemp()
    monkeypatch.setattr(
        "snodo.infrastructure.model_discovery._cache_path",
        lambda: Path(d) / "model_cache.json",
    )
    return Path(d)


# === Provider-level tests ===

class TestDiscoverAnthropic:
    def test_returns_models(self, anthropic_cfg):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [
                {"id": "claude-sonnet-4-20250514", "display_name": "Claude Sonnet 4"},
                {"id": "claude-3-5-haiku-20241022", "display_name": "Claude 3.5 Haiku"},
            ]
        }
        mock_resp.raise_for_status.return_value = None

        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-ant-test"}):
            with patch("httpx.get", return_value=mock_resp) as mock_get:
                results = _discover_anthropic(anthropic_cfg)

        assert len(results) == 2
        assert results[0].provider == "anthropic"
        assert results[0].id == "claude-sonnet-4-20250514"
        assert results[0].display_name == "Claude Sonnet 4"
        assert results[1].id == "claude-3-5-haiku-20241022"

        call_kwargs = mock_get.call_args[1]
        assert call_kwargs["headers"]["X-Api-Key"] == "sk-ant-test"
        assert call_kwargs["headers"]["anthropic-version"] == "2023-06-01"

    def test_no_api_key_returns_empty(self, anthropic_cfg):
        with patch.dict("os.environ", {}, clear=True):
            results = _discover_anthropic(anthropic_cfg)
        assert results == []

    def test_http_error_returns_empty(self, anthropic_cfg):
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-test"}):
            with patch("httpx.get", side_effect=Exception("Connection refused")):
                results = _discover_anthropic(anthropic_cfg)
        assert results == []


class TestDiscoverOpenRouter:
    def test_returns_models(self, openrouter_cfg):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [
                {"id": "openai/gpt-4o", "name": "GPT-4o", "context_length": 128000},
                {"id": "anthropic/claude-sonnet-4-20250514", "extra": "ignored"},
            ]
        }
        mock_resp.raise_for_status.return_value = None

        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-test"}):
            with patch("httpx.get", return_value=mock_resp) as mock_get:
                results = _discover_openrouter(openrouter_cfg)

        assert len(results) == 2
        assert results[0].provider == "openrouter"
        assert results[0].id == "openai/gpt-4o"
        assert results[0].full_string == "openrouter/openai/gpt-4o"
        assert results[0].display_name == "GPT-4o"
        assert results[0].context_window == 128000
        assert results[1].full_string == "openrouter/anthropic/claude-sonnet-4-20250514"
        assert results[1].display_name == "anthropic/claude-sonnet-4-20250514"
        assert results[1].context_window == 0

        call_kwargs = mock_get.call_args[1]
        assert call_kwargs["headers"]["Authorization"] == "Bearer sk-or-test"

    def test_vendor_name_does_not_collide_with_other_provider(self, openrouter_cfg):
        response = MagicMock()
        response.json.return_value = {"data": [{"id": "anthropic/model-x"}]}
        response.raise_for_status.return_value = None

        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-test"}):
            with patch("httpx.get", return_value=response):
                result = _discover_openrouter(openrouter_cfg)[0]

        assert result.id == "anthropic/model-x"
        assert result.full_string == "openrouter/anthropic/model-x"
        assert result.full_string != "anthropic/model-x"

    @pytest.mark.parametrize("suffix", [":free", ":nitro"])
    def test_variant_suffix_is_preserved(self, openrouter_cfg, suffix):
        model_id = f"vendor/model{suffix}"
        response = MagicMock()
        response.json.return_value = {"data": [{"id": model_id, "name": f"Model {suffix}"}]}
        response.raise_for_status.return_value = None

        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-test"}):
            with patch("httpx.get", return_value=response):
                result = _discover_openrouter(openrouter_cfg)[0]

        assert result.id == model_id
        assert result.full_string == f"openrouter/{model_id}"
        assert result.display_name == f"Model {suffix}"

    @pytest.mark.parametrize("context_length", ["unknown", None, 12.5])
    def test_invalid_context_length_defaults_to_zero(self, openrouter_cfg, context_length):
        response = MagicMock()
        response.json.return_value = {
            "data": [{"id": "vendor/model", "context_length": context_length}]
        }
        response.raise_for_status.return_value = None

        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-test"}):
            with patch("httpx.get", return_value=response):
                result = _discover_openrouter(openrouter_cfg)[0]

        assert result.context_window == 0


class TestDiscoverGoogle:
    def test_returns_models_strips_prefix(self, google_cfg):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "models": [
                {"name": "models/gemini-2.0-flash-exp",
                 "displayName": "Gemini 2.0 Flash",
                 "inputTokenLimit": 1048576},
                {"name": "models/gemini-2.5-pro-exp-03-25",
                 "displayName": "Gemini 2.5 Pro",
                 "inputTokenLimit": 1048576},
            ]
        }
        mock_resp.raise_for_status.return_value = None

        with patch.dict("os.environ", {"GEMINI_API_KEY": "g-key"}):
            with patch("httpx.get", return_value=mock_resp) as mock_get:
                results = _discover_google(google_cfg)

        assert len(results) == 2
        assert results[0].id == "gemini-2.0-flash-exp"  # "models/" stripped
        assert results[0].full_string == "gemini/gemini-2.0-flash-exp"
        assert results[0].context_window == 1048576
        assert results[1].id == "gemini-2.5-pro-exp-03-25"

        call_kwargs = mock_get.call_args[1]
        assert call_kwargs["params"]["key"] == "g-key"

    def test_no_models_prefix(self, google_cfg):
        """A model name without 'models/' prefix keeps its full name."""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "models": [{"name": "palm2", "displayName": "PaLM 2"}]
        }
        mock_resp.raise_for_status.return_value = None

        with patch.dict("os.environ", {"GEMINI_API_KEY": "g-key"}):
            with patch("httpx.get", return_value=mock_resp):
                results = _discover_google(google_cfg)

        assert len(results) == 1
        assert results[0].id == "palm2"


# === Cache tests ===

class TestCache:
    def test_read_cache_hit_within_ttl(self, temp_cache_dir):
        models = [
            {"provider": "anthropic", "id": "claude-1", "full_string": "claude-1", "display_name": "", "context_window": 0},
        ]
        _write_cache(models)

        result = _read_cache()
        assert result is not None
        assert len(result) == 1
        assert result[0]["id"] == "claude-1"

    def test_read_cache_expired(self):
        """Cache with expired TTL returns None."""
        with tempfile.TemporaryDirectory() as d:
            cache_path = Path(d) / "model_cache.json"
            with patch("snodo.infrastructure.model_discovery._cache_path", return_value=cache_path):
                models = [{"provider": "a", "id": "old", "full_string": "old", "display_name": "", "context_window": 0}]
                _write_cache(models)

                # Rewrite with old timestamp
                payload = {"timestamp": time.time() - _CACHE_TTL_SECONDS - 10, "models": models}
                cache_path.write_text(json.dumps(payload))

                result = _read_cache()
                assert result is None  # expired

    def test_read_cache_missing_file(self, temp_cache_dir):
        result = _read_cache()
        assert result is None


class TestDiscoverModels:
    def test_encrypted_provider_key_is_decrypted_for_discovery(self, tmp_path, monkeypatch, temp_cache_dir):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("OPENAI_API_KEY", "wrong-env-key")
        manager = ConfigManager(config_dir=tmp_path / ".snodo")
        manager.save({"providers": {"openai": {
            "api_key": "sk-decrypted", "api_key_env": "OPENAI_API_KEY",
            "models_endpoint": "https://api.openai.com/v1/models",
        }}})
        assert manager.encrypt_provider_keys() == ["openai"]
        providers = {"openai": manager.get_providers()["openai"]}

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"id": "gpt-test"}]}
        with patch("httpx.get", return_value=mock_resp) as mock_get:
            results = discover_models(providers, force_refresh=True)

        assert [model.id for model in results] == ["gpt-test"]
        assert mock_get.call_args.kwargs["headers"]["Authorization"] == "Bearer sk-decrypted"

    def test_unreadable_encrypted_key_names_provider_without_using_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("OPENAI_API_KEY", "wrong-env-key")
        pc = ProviderConfig(api_key="@keys/openai.key", api_key_env="OPENAI_API_KEY")
        with patch("httpx.get") as mock_get:
            with pytest.raises(ConfigError, match="Unable to decrypt API key for provider 'openai'") as exc:
                _discover_openai_compatible(pc)
        assert "@keys/openai.key" in str(exc.value)
        mock_get.assert_not_called()

    def test_cache_hit_no_http(self, temp_cache_dir):
        models = [
            {"provider": "anthropic", "id": "cached-1", "full_string": "cached-1", "display_name": "", "context_window": 0},
        ]
        _write_cache(models)

        with patch("httpx.get") as mock_get:
            result = discover_models({})

        assert len(result) == 1
        assert result[0].id == "cached-1"
        mock_get.assert_not_called()

    def test_force_refresh_bypasses_cache(self, temp_cache_dir):
        models = [
            {"provider": "anthropic", "id": "stale", "full_string": "stale", "display_name": "", "context_window": 0},
        ]
        _write_cache(models)

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": [{"id": "fresh-model"}]}
        mock_resp.raise_for_status.return_value = None

        providers = {"anthropic": ProviderConfig(api_key_env="ANTHROPIC_API_KEY", models_endpoint="https://x.com")}
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk"}):
            with patch("httpx.get", return_value=mock_resp):
                result = discover_models(providers, force_refresh=True)

        assert len(result) == 1
        assert result[0].id == "fresh-model"

    def test_provider_failure_does_not_raise(self, temp_cache_dir):
        providers = {
            "anthropic": ProviderConfig(api_key_env="ANTHROPIC_API_KEY", models_endpoint="https://x.com"),
        }
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk"}):
            with patch("httpx.get", side_effect=Exception("network down")):
                result = discover_models(providers, force_refresh=True)

        # Returns empty list for fresh cache miss with all providers failing
        assert result == []

    def test_unknown_provider_skipped(self, temp_cache_dir):
        providers = {"unknown_provider": ProviderConfig()}
        with patch("httpx.get") as mock_get:
            result = discover_models(providers, force_refresh=True)

        assert result == []
        mock_get.assert_not_called()

    def test_provider_config_importable_from_infrastructure(self):
        """ProviderConfig is importable from infrastructure.config."""
        from snodo.infrastructure.config import DEFAULT_PROVIDER_CATALOG, ProviderConfig
        assert ProviderConfig is not None
        assert len(DEFAULT_PROVIDER_CATALOG) == 7


def test_oauth_provider_without_endpoint_lists_litellm_models_without_network(monkeypatch, temp_cache_dir):
    from snodo.infrastructure.model_discovery import _discover_openai_compatible

    provider = ProviderConfig(auth="chatgpt-oauth")
    model_map = {
        "chatgpt/gpt-test": {
            "litellm_provider": "chatgpt",
            "max_input_tokens": 128000,
        },
        "chatgpt/other-test": {
            "litellm_provider": "chatgpt",
            "max_input_tokens": 64000,
        },
        "openai/not-chatgpt": {
            "litellm_provider": "openai",
            "max_input_tokens": 32000,
        },
    }
    monkeypatch.setattr("litellm.model_cost", model_map)
    monkeypatch.setattr(
        "snodo.infrastructure.model_discovery._resolve_api_key",
        lambda *args: pytest.fail("OAuth discovery must not resolve an API key"),
    )
    with patch("httpx.get") as mock_get:
        results = _discover_openai_compatible(provider, provider_name="chatgpt")
        all_provider_results = discover_models({"chatgpt": provider}, force_refresh=True)

    assert [(model.provider, model.id, model.context_window) for model in results] == [
        ("chatgpt", "gpt-test", 128000),
        ("chatgpt", "other-test", 64000),
    ]
    assert [model.id for model in all_provider_results] == ["gpt-test", "other-test"]
    mock_get.assert_not_called()


def test_oauth_provider_without_models_endpoint_is_quiet_and_does_not_resolve_key(
    monkeypatch,
):
    provider = ProviderConfig(auth="chatgpt-oauth")
    monkeypatch.setattr("litellm.model_cost", {})
    monkeypatch.setattr(
        "snodo.infrastructure.model_discovery._resolve_api_key",
        lambda *args: pytest.fail("OAuth discovery must not resolve an API key"),
    )
    with patch("httpx.get") as mock_get:
        results = _discover_openai_compatible(provider, provider_name="chatgpt")

    assert results == []
    mock_get.assert_not_called()


def test_api_key_provider_discovery_still_resolves_key(monkeypatch):
    provider = ProviderConfig(api_key="secret", models_endpoint="https://example.test/models")
    response = MagicMock()
    response.json.return_value = {"data": []}
    monkeypatch.setattr(
        "snodo.infrastructure.model_discovery._resolve_api_key", lambda *args: "secret"
    )
    get = MagicMock(return_value=response)
    monkeypatch.setattr("httpx.get", get)
    _discover_openai_compatible(provider, provider_name="custom")
    assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer secret"


def test_snodo_cloud_oauth_credential_is_registered_in_fresh_process(tmp_path):
    snodo_home = tmp_path / "snodo-home"
    snodo_home.mkdir()
    (snodo_home / "cloud_oauth.json").write_text(json.dumps({
        "client_id": "test-client",
        "access_token": "oauth-access-token",
        "expires_at": time.time() + 3600,
    }))
    code = """
from snodo.infrastructure.config import ProviderConfig
from snodo.infrastructure.model_discovery import _resolve_api_key
assert _resolve_api_key("snodo-cloud", ProviderConfig()) == "oauth-access-token"
"""
    env = os.environ.copy()
    env["SNODO_HOME"] = str(snodo_home)
    subprocess.run([sys.executable, "-c", code], check=True, env=env)


def test_snodo_cloud_missing_credential_warning_names_consulted_sources(caplog, monkeypatch):
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    assert _resolve_api_key("snodo-cloud", ProviderConfig()) is None
    assert "cloud sign-in token" in caplog.text
    assert "cloud.api_key" in caplog.text


def test_snodo_cloud_discovery_without_credential_skips_request_and_prompts_login(monkeypatch, caplog):
    provider = ProviderConfig(models_endpoint="https://cloud.snodo.dev/v1/models")
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    with patch("httpx.get") as mock_get:
        results = _discover_openai_compatible(provider, provider_name="snodo-cloud")

    assert results == []
    mock_get.assert_not_called()
    assert "snodo cloud login" in caplog.text


def test_openai_compatible_provider_without_key_still_sends_request(monkeypatch):
    provider = ProviderConfig(models_endpoint="http://localhost:1234/v1/models")
    response = MagicMock()
    response.json.return_value = {"data": []}
    monkeypatch.setattr(
        "snodo.infrastructure.model_discovery._resolve_api_key", lambda *args: None
    )
    with patch("httpx.get", return_value=response) as mock_get:
        results = _discover_openai_compatible(provider, provider_name="local-server")

    assert results == []
    mock_get.assert_called_once()


def test_nvidia_with_only_key_discovers_from_default_endpoint(tmp_path, monkeypatch, temp_cache_dir):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    manager = ConfigManager(config_dir=tmp_path)
    manager.save({"providers": {"nvidia": {"api_key": "nvapi-test"}}})

    response = MagicMock()
    response.json.return_value = {"data": [{"id": "meta/llama-3.1-8b-instruct"}]}
    response.raise_for_status.return_value = None

    providers = {"nvidia": manager.get_providers()["nvidia"]}
    with patch("httpx.get", return_value=response) as mock_get:
        results = discover_models(providers, force_refresh=True)

    assert mock_get.call_args.args[0] == "https://integrate.api.nvidia.com/v1/models"
    assert mock_get.call_args.kwargs["headers"]["Authorization"] == "Bearer nvapi-test"
    assert [model.full_string for model in results] == ["nvidia/meta/llama-3.1-8b-instruct"]
