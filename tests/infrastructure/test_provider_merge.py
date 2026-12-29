"""Provider catalog defaults are inherited field by field."""

from snodo.config import ConfigManager, DEFAULT_PROVIDER_CATALOG


def manager_with_config(tmp_path, text):
    (tmp_path / "config.yml").write_text(text)
    return ConfigManager(config_dir=tmp_path)


def test_empty_builtin_block_inherits_catalog(tmp_path):
    manager = manager_with_config(tmp_path, "providers:\n  openrouter: {}\n")

    provider = manager.get_providers()["openrouter"]
    catalog = DEFAULT_PROVIDER_CATALOG["openrouter"]
    assert provider.models_endpoint == catalog.models_endpoint
    assert provider.api_key_env == catalog.api_key_env
    assert provider.probe_model == catalog.probe_model


def test_written_builtin_field_overrides_only_that_field(tmp_path):
    manager = manager_with_config(
        tmp_path,
        'providers:\n  openrouter:\n    base_url: "https://example.test/v1"\n',
    )

    provider = manager.get_providers()["openrouter"]
    assert provider.base_url == "https://example.test/v1"
    assert provider.models_endpoint == DEFAULT_PROVIDER_CATALOG["openrouter"].models_endpoint


def test_custom_provider_does_not_inherit_catalog_fields(tmp_path):
    manager = manager_with_config(tmp_path, "providers:\n  custom:\n    base_url: https://custom.test\n")

    provider = manager.get_providers()["custom"]
    assert provider.base_url == "https://custom.test"
    assert provider.models_endpoint == ""
    assert provider.api_key_env == ""


def test_oauth_builtin_does_not_inherit_credentials(tmp_path):
    manager = manager_with_config(tmp_path, "providers:\n  openai:\n    auth: chatgpt-oauth\n")

    provider = manager.get_providers()["openai"]
    assert provider.auth == "chatgpt-oauth"
    assert provider.api_key == provider.api_key_env == provider.api_key_ref == ""


def test_remove_builtin_credentials_keeps_noncredential_catalog_defaults(tmp_path):
    manager = manager_with_config(
        tmp_path,
        "providers:\n  openai:\n    api_key: secret\n    api_key_env: CUSTOM_KEY\n    api_key_ref: env:OTHER_KEY\n",
    )

    assert manager.remove_key("openai") is True
    provider = manager.get_providers()["openai"]
    assert provider.api_key == provider.api_key_env == provider.api_key_ref == ""
    assert provider.models_endpoint == DEFAULT_PROVIDER_CATALOG["openai"].models_endpoint


def test_nvidia_is_known_from_key_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    manager = manager_with_config(
        tmp_path,
        "providers:\n  nvidia:\n    api_key: nvapi-test\n",
    )

    provider = manager.get_providers()["nvidia"]
    assert provider.api_key_env == "NVIDIA_API_KEY"
    assert provider.base_url == "https://integrate.api.nvidia.com/v1"
    assert provider.models_endpoint == "https://integrate.api.nvidia.com/v1/models"
    assert provider.litellm_provider == "openai"

    model = "nvidia/meta/llama-3.1-8b-instruct"
    assert ConfigManager.resolve_api_base(model) == "https://integrate.api.nvidia.com/v1"
    assert ConfigManager.resolve_litellm_provider(model) == "openai"
    assert ConfigManager.resolve_litellm_model(model) == "openai/meta/llama-3.1-8b-instruct"
    assert manager.get_key_for_model(model) == "nvapi-test"


def test_nvidia_key_comes_from_environment_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-from-env")
    manager = manager_with_config(tmp_path, "providers:\n  nvidia: {}\n")

    assert manager.get_key("nvidia") == "nvapi-from-env"


def test_nvidia_written_base_url_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    manager = manager_with_config(
        tmp_path,
        'providers:\n  nvidia:\n    api_key: nvapi-test\n    base_url: "https://example.test/v1"\n',
    )

    provider = manager.get_providers()["nvidia"]
    assert provider.base_url == "https://example.test/v1"
    assert provider.models_endpoint == "https://integrate.api.nvidia.com/v1/models"
    assert ConfigManager.resolve_api_base("nvidia/meta/llama-3.1-8b-instruct") == "https://example.test/v1"
